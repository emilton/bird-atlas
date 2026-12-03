// This file is mounted into the upstream detections package by a Go build overlay.
package detections

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strconv"
	"sync"
	"syscall"
	"testing"
	"time"

	"github.com/labstack/echo/v4"
	"github.com/stretchr/testify/require"
	"github.com/tphakala/birdnet-go/internal/api/v2/apitest"
	"github.com/tphakala/birdnet-go/internal/api/v2/media"
	"github.com/tphakala/birdnet-go/internal/audiocore/wav"
	"github.com/tphakala/birdnet-go/internal/classifier"
	"github.com/tphakala/birdnet-go/internal/conf"
	v2 "github.com/tphakala/birdnet-go/internal/datastore/v2"
	"github.com/tphakala/birdnet-go/internal/datastore/v2/entities"
	"github.com/tphakala/birdnet-go/internal/datastore/v2only"
	"github.com/tphakala/birdnet-go/internal/detection"
	"github.com/tphakala/birdnet-go/internal/openfauna"
	wavpcm "github.com/tphakala/go-wav/pcm"
)

const labRate = 48000
const labWindow = labRate * 3
const labHistory = 10000

type labHit struct {
	StartSeconds float64 `json:"start_s"`
	Species      string  `json:"species"`
	Score        float32 `json:"score"`
}

type labTiming struct {
	N   int     `json:"n"`
	P50 float64 `json:"p50_ms"`
	P95 float64 `json:"p95_ms"`
}

func labTimings(samples []float64) labTiming {
	values := slices.Clone(samples)
	slices.Sort(values)
	percentile := func(p float64) float64 { return values[int(math.Ceil(float64(len(values))*p))-1] }
	return labTiming{len(values), percentile(.50), percentile(.95)}
}

func labMillis(start time.Time) float64 {
	return float64(time.Since(start)) / float64(time.Millisecond)
}

func labFixture(t *testing.T, path string) []byte {
	t.Helper()
	f, err := os.Open(path)
	require.NoError(t, err)
	defer f.Close()
	decoder, err := wavpcm.NewDecoder(f)
	require.NoError(t, err)
	info := decoder.Info()
	require.Equal(t, labRate, info.SampleRate)
	require.Equal(t, 1, info.Channels)
	require.Equal(t, 16, info.BitDepth)
	pcm, err := io.ReadAll(decoder)
	require.NoError(t, err)
	require.GreaterOrEqual(t, len(pcm), 15*labRate*2, "the replay needs at least one 15-second clip")
	require.Zero(t, len(pcm)%2, "expected whole S16 samples")
	return pcm
}

func labStore(t *testing.T, settings *conf.Settings) (*Handler, v2.Manager) {
	t.Helper()
	settings.Output.SQLite.Enabled = true
	settings.Output.SQLite.Path = filepath.Join(t.TempDir(), "observations.db")
	ds, err := v2only.InitializeFreshInstall(settings, nil, nil)
	require.NoError(t, err)
	t.Cleanup(func() { require.NoError(t, ds.Close()) })
	manager := ds.Manager()
	core := apitest.NewCore(t, apitest.WithDatastore(ds), apitest.WithSettings(settings))
	core.Repo = v2only.NewDetectionRepository(ds)
	core.V2Manager = manager
	t.Cleanup(v2.ResetDatabaseMode)
	h := buildTestHandler(t, core, nil, nil)
	h.RegisterDetectionRoutes(core.Group)
	media.New(core, nil).RegisterRoutes(core.Group)
	return h, manager
}

func labRequest(t *testing.T, e *echo.Echo, path, byteRange string, code int) (*httptest.ResponseRecorder, float64) {
	t.Helper()
	req := httptest.NewRequest(http.MethodGet, path, nil)
	if byteRange != "" {
		req.Header.Set("Range", byteRange)
	}
	out := httptest.NewRecorder()
	start := time.Now()
	e.ServeHTTP(out, req)
	ms := labMillis(start)
	require.Equalf(t, code, out.Code, "GET %s", path)
	return out, ms
}

func TestStationReplay(t *testing.T) {
	repo := os.Getenv("STATION_REPO")
	threads, err := strconv.Atoi(os.Getenv("STATION_THREADS"))
	require.NoError(t, err)
	overlap, err := strconv.ParseFloat(os.Getenv("STATION_OVERLAP"), 64)
	require.NoError(t, err)
	threshold := float32(0.70) // Original benchmark protocol when a station profile is absent.
	if raw, ok := os.LookupEnv("STATION_THRESHOLD"); ok {
		value, err := strconv.ParseFloat(raw, 32)
		require.NoError(t, err)
		threshold = float32(value)
	}
	overrides := map[string]float32{}
	if raw := os.Getenv("STATION_SPECIES_THRESHOLDS"); raw != "" {
		require.NoError(t, json.Unmarshal([]byte(raw), &overrides))
	}
	step := int(math.Round((3 - overlap) * labRate))
	require.Positive(t, step)
	settings := apitest.NewValidTestSettings()
	settings.BirdNET.ModelPath = filepath.Join(repo, "internal/classifier/data/BirdNET_INT8_ARM.onnx")
	settings.BirdNET.LabelPath = filepath.Join(repo, "internal/classifier/data/labels/V2.4/BirdNET_GLOBAL_6K_V2.4_Labels_en_us.txt")
	settings.BirdNET.Sensitivity = 1
	settings.BirdNET.Locale = "en-us"
	settings.BirdNET.Threads = threads
	settings.BirdNET.ONNXRuntimePath = os.Getenv("STATION_ORT")
	settings.BirdNET.Backend = "onnx"
	settings.BirdNET.Overlap = overlap
	settings.Realtime.Weather.Provider = "none"

	h, manager := labStore(t, settings)
	pcm := labFixture(t, os.Getenv("STATION_FIXTURE"))
	start := time.Now()
	bn, err := classifier.NewBirdNET(settings, nil, nil)
	require.NoError(t, err)
	loadMS := labMillis(start)
	t.Cleanup(bn.Delete)

	// Seed history once so the recent-list workload has an indexed table to traverse.
	db := manager.DB()
	var model entities.AIModel
	require.NoError(t, db.Where("name = ?", detection.DefaultModelName).First(&model).Error)
	var kind entities.LabelType
	require.NoError(t, db.Where("name = ?", entities.LabelTypeSpecies).First(&kind).Error)
	label := entities.Label{ModelID: model.ID, LabelTypeID: kind.ID, ScientificName: "Haemorhous mexicanus"}
	require.NoError(t, db.Create(&label).Error)
	startUTC := time.Unix(1700000000, 0).UTC()
	const clipName = "fixture.wav"
	require.NoError(t, db.Exec(`WITH RECURSIVE seq(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM seq WHERE i < ?)
		INSERT INTO detections (model_id,label_id,detected_at,confidence,clip_name)
		SELECT ?, ?, ? + i, 0.85, ? FROM seq`, labHistory, model.ID, label.ID, startUTC.Unix(), clipName).Error)
	clipPath := filepath.Join(h.SFS.BaseDir(), clipName)
	start = time.Now()
	require.NoError(t, wav.EncodePCM(t.Context(), &wav.Options{OutputPath: clipPath, PCMData: pcm[:15*labRate*2], SampleRate: labRate, BitDepth: 16}))
	wavMS := labMillis(start)
	stored, err := os.ReadFile(clipPath)
	require.NoError(t, err)
	clipURL := fmt.Sprintf("/api/v2/audio/%d", labHistory)
	recentURL := "/api/v2/detections/recent?limit=20"
	list, firstListMS := labRequest(t, h.Echo, recentURL, "", 200)
	var rows []DetectionResponse
	require.NoError(t, json.Unmarshal(list.Body.Bytes(), &rows))
	require.Len(t, rows, 20)
	require.EqualValues(t, labHistory, rows[0].ID)
	full, fullMS := labRequest(t, h.Echo, clipURL, "", 200)
	require.True(t, bytes.Equal(full.Body.Bytes(), stored), "full clip mismatch")
	require.Equal(t, "bytes", full.Header().Get("Accept-Ranges"))
	seek := func() float64 {
		part, ms := labRequest(t, h.Echo, clipURL, "bytes=65536-69631", 206)
		require.Equal(t, fmt.Sprintf("bytes 65536-69631/%d", len(stored)), part.Header().Get("Content-Range"))
		require.True(t, bytes.Equal(part.Body.Bytes(), stored[65536:69632]), "seek payload mismatch")
		return ms
	}
	seek()
	// Repeatedly serve a page and a seek on another goroutine while the model runs.
	// The worker only records errors. Assertions stay on the test goroutine.
	stop := make(chan struct{})
	ready := make(chan struct{})
	type reads struct {
		list, seek []float64
		err        error
	}
	done := make(chan reads, 1)
	go func() {
		var r reads
		defer func() { done <- r }()
		for i := 0; ; i++ {
			select {
			case <-stop:
				return
			default:
			}
			for _, item := range []struct {
				url, byteRange string
				code           int
				times          *[]float64
			}{
				{recentURL, "", 200, &r.list}, {clipURL, "bytes=65536-69631", 206, &r.seek},
			} {
				req := httptest.NewRequest("GET", item.url, nil)
				if item.byteRange != "" {
					req.Header.Set("Range", item.byteRange)
				}
				rec := httptest.NewRecorder()
				at := time.Now()
				h.Echo.ServeHTTP(rec, req)
				*item.times = append(*item.times, labMillis(at))
				if rec.Code != item.code || (item.code == 206 && !bytes.Equal(rec.Body.Bytes(), stored[65536:69632])) {
					r.err = fmt.Errorf("concurrent %s returned %d or incorrect bytes", item.url, rec.Code)
					if i == 0 {
						close(ready)
					}
					return
				}
			}
			if i == 0 {
				close(ready)
			}
			time.Sleep(10 * time.Millisecond)
		}
	}()
	<-ready
	var response reads
	stopReader := sync.OnceFunc(func() { close(stop); response = <-done })
	t.Cleanup(stopReader)

	window := make([]float32, labWindow)
	times := []float64{}
	hits := []labHit{}
	var lastClip string
	var lastID uint
	for offset := 0; offset+labWindow <= len(pcm)/2; offset += step {
		for i := range window {
			window[i] = float32(int16(binary.LittleEndian.Uint16(pcm[(offset+i)*2:]))) / 32768
		}
		at := time.Now()
		result, err := bn.Predict(t.Context(), [][]float32{window})
		times = append(times, labMillis(at))
		require.NoError(t, err)
		require.NotEmpty(t, result)
		sp := detection.ParseSpeciesString(result[0].Species)
		cutoff, ok := overrides[sp.ScientificName]
		if !ok {
			cutoff = threshold
		}
		if result[0].Confidence >= cutoff {
			hit := labHit{float64(offset) / labRate, sp.ScientificName, result[0].Confidence}
			hits = append(hits, hit)
			lastClip = fmt.Sprintf("replay-%06d.wav", offset)
			clipStart := min(max(0, offset-3*labRate), len(pcm)/2-15*labRate)
			clipPCM := pcm[clipStart*2 : (clipStart+15*labRate)*2]
			require.NoError(t, wav.EncodePCM(t.Context(), &wav.Options{OutputPath: filepath.Join(h.SFS.BaseDir(), lastClip), PCMData: clipPCM, SampleRate: labRate, BitDepth: 16}))
			event := detection.Result{ClipName: lastClip, ClipSampleRate: labRate, Timestamp: startUTC.Add(time.Duration(labHistory+int(hit.StartSeconds)+1) * time.Second),
				Species: sp, Confidence: float64(hit.Score), Model: detection.DefaultModelInfo()}
			require.NoError(t, h.Repo.Save(t.Context(), &event, nil))
			require.Positive(t, event.ID)
			lastID = event.ID
		}
	}
	stopReader()
	require.NoError(t, response.err)
	require.NotEmpty(t, response.seek)
	if lastID > 0 {
		page, _ := labRequest(t, h.Echo, recentURL, "", 200)
		require.NoError(t, json.Unmarshal(page.Body.Bytes(), &rows))
		require.True(t, slices.ContainsFunc(rows, func(row DetectionResponse) bool {
			return row.ID == lastID && row.ClipName == lastClip
		}), "new detection and clip must appear in the recent list")
		raw, err := os.ReadFile(filepath.Join(h.SFS.BaseDir(), lastClip))
		require.NoError(t, err)
		played, _ := labRequest(t, h.Echo, fmt.Sprintf("/api/v2/audio/%d", lastID), "bytes=0-4095", 206)
		require.True(t, bytes.Equal(raw[:4096], played.Body.Bytes()), "replay detection's clip differs")
	}
	var count int64
	require.NoError(t, db.Model(&entities.Detection{}).Count(&count).Error)
	require.EqualValues(t, labHistory+len(hits), count)
	// Deliberately independent of overlap: the species remains available offline even if this pass misses it.
	ix, err := openfauna.BuildIndex([]string{"Haemorhous mexicanus"}, "en")
	require.NoError(t, err)
	m, ok := ix.Meta("Haemorhous mexicanus")
	require.True(t, ok)
	require.Equal(t, "Fringillidae", m.Family)
	report := map[string]any{
		"samples_ms": map[string][]float64{
			"inference":            times,
			"recent_during_replay": response.list,
			"seek_during_replay":   response.seek,
		},
		"threshold":            threshold,
		"species_thresholds":   overrides,
		"step_samples":         step,
		"sample_rate_hz":       labRate,
		"recording_seconds":    float64(len(pcm)) / (2 * labRate),
		"history_rows":         labHistory,
		"windows":              len(times),
		"hits":                 hits,
		"stored_replay_hits":   len(hits),
		"classifier_load_ms":   loadMS,
		"inference":            labTimings(times),
		"recent_during_replay": labTimings(response.list),
		"seek_during_replay":   labTimings(response.seek),
		"first_recent_ms":      firstListMS,
		"full_clip_ms":         fullMS,
		"wav_encode_ms":        wavMS,
		"clip_bytes":           len(stored),
		"offline_family":       m.Family,
	}
	var usage syscall.Rusage
	require.NoError(t, syscall.Getrusage(syscall.RUSAGE_SELF, &usage))
	peakBytes := int64(usage.Maxrss)
	if runtime.GOOS == "linux" {
		peakBytes *= 1024
	}
	report["peak_process_rss_mib"] = float64(peakBytes) / (1 << 20)
	data, err := json.MarshalIndent(report, "", "  ")
	require.NoError(t, err)
	require.NoError(t, os.WriteFile(os.Getenv("STATION_METRICS"), data, 0600))
}
