// Mounted alongside replay_test.go by the station benchmark build overlay.
package detections

import (
	"encoding/binary"
	"encoding/json"
	"os"
	"path/filepath"
	"strconv"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"github.com/tphakala/birdnet-go/internal/api/v2/apitest"
	"github.com/tphakala/birdnet-go/internal/classifier"
	"github.com/tphakala/birdnet-go/internal/detection"
)

// TestStationHour runs the installed classifier once per complete audio window.
// A fresh process per overlap isolates memory measurements and model state.
func TestStationHour(t *testing.T) {
	root := os.Getenv("STATION_REPO")
	corpus := os.Getenv("STATION_CORPUS")
	require.NotEmpty(t, corpus)
	var manifest struct {
		Clips []struct {
			ID   string
			File string
		}
	}
	raw, err := os.ReadFile(filepath.Join(corpus, "manifest.json"))
	require.NoError(t, err)
	require.NoError(t, json.Unmarshal(raw, &manifest))
	require.NotEmpty(t, manifest.Clips)
	overlap, err := strconv.ParseFloat(os.Getenv("STATION_OVERLAP"), 64)
	require.NoError(t, err)
	require.Contains(t, []float64{0, 0.75, 1.5}, overlap)
	step := int((3 - overlap) * labRate)
	settings := apitest.NewValidTestSettings()
	data := filepath.Join(root, "internal/classifier/data")
	settings.BirdNET.ModelPath = filepath.Join(data, "BirdNET_INT8_ARM.onnx")
	settings.BirdNET.LabelPath = filepath.Join(data, "labels/V2.4/BirdNET_GLOBAL_6K_V2.4_Labels_en_us.txt")
	settings.BirdNET.Backend = "onnx"
	settings.BirdNET.ONNXRuntimePath = os.Getenv("STATION_ORT")
	settings.BirdNET.Threads = 3
	settings.BirdNET.Sensitivity = 1
	settings.BirdNET.Locale = "en-us"
	settings.BirdNET.Overlap = overlap
	settings.Realtime.Weather.Provider = "none"
	model, err := classifier.NewBirdNET(settings, nil, nil)
	require.NoError(t, err)
	t.Cleanup(model.Delete)
	file, err := os.OpenFile(os.Getenv("STATION_METRICS"), os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	require.NoError(t, err)
	defer file.Close()
	enc := json.NewEncoder(file)
	window := make([]float32, labWindow)
	for _, clip := range manifest.Clips {
		pcm := labFixture(t, filepath.Join(corpus, clip.File))
		require.Equal(t, 60*labRate*2, len(pcm))
		hits := []labHit{}
		times := []float64{}
		for offset := 0; offset+labWindow <= len(pcm)/2; offset += step {
			for i := range window {
				window[i] = float32(int16(binary.LittleEndian.Uint16(pcm[2*(offset+i):]))) / 32768
			}
			started := time.Now()
			results, err := model.Predict(t.Context(), [][]float32{window})
			times = append(times, labMillis(started))
			require.NoError(t, err)
			for _, result := range results {
				if result.Confidence >= 0.70 {
					species := detection.ParseSpeciesString(result.Species)
					hits = append(hits, labHit{float64(offset) / labRate, species.ScientificName, result.Confidence})
				}
			}
		}
		require.NoError(t, enc.Encode(map[string]any{"id": clip.ID, "overlap_s": overlap, "windows": len(times), "inference_ms": times, "hits": hits}))
		require.NoError(t, file.Sync())
	}
}
