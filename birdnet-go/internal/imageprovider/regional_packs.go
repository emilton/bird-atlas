// Local, read-only photo packs are indexed at startup, independently of the
// expiring provider cache and the detections database.
package imageprovider

import (
	"encoding/json"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strings"

	"github.com/tphakala/birdnet-go/internal/errors"
	"github.com/tphakala/birdnet-go/internal/logger"
)

const regionalPacksDir = "regional-packs"

type packedPhoto struct {
	image BirdImage
	path  string
}

type regionalManifest struct {
	Version int `json:"version"`
	Species []struct {
		ScientificName string   `json:"scientificName"`
		LookupNames    []string `json:"lookupNames"`
		Code           string   `json:"code"`
		Photo          string   `json:"photo"`
		PhotoURL       string   `json:"photoURL"`
		AuthorName     string   `json:"authorName"`
		LicenseName    string   `json:"licenseName"`
		LicenseURL     string   `json:"licenseURL"`
	} `json:"species"`
}

func (c *ImageFileCache) loadRegionalPacks(dir string) {
	packs, err := os.ReadDir(dir)
	if err != nil {
		if !errors.Is(err, fs.ErrNotExist) {
			GetLogger().Warn("Cannot list regional photo packs", logger.Error(err))
		}
		return
	}
	c.regionalPhotos = make(map[string]packedPhoto)
	for _, pack := range packs { // ReadDir uses lexical order, including for overlapping regions.
		if !pack.IsDir() {
			continue
		}
		packDir := filepath.Join(dir, pack.Name())
		if err := c.loadPhotoPack(packDir); err != nil {
			GetLogger().Warn("Cannot load regional photo pack", logger.String("pack", pack.Name()), logger.Error(err))
		}
	}
}

func (c *ImageFileCache) loadPhotoPack(dir string) error {
	manifest, err := os.Open(filepath.Join(dir, "species.json"))
	if err != nil {
		return err
	}
	defer func() { _ = manifest.Close() }()
	var pack regionalManifest
	if err := json.NewDecoder(manifest).Decode(&pack); err != nil {
		return err
	}
	if pack.Version != 1 {
		return fmt.Errorf("unsupported regional photo pack version %d", pack.Version)
	}
	images, err := os.Lstat(filepath.Join(dir, "images"))
	if err != nil {
		return err
	}
	if !images.IsDir() {
		return errors.NewStd("regional images must be a directory")
	}
	var skipped int
	for _, record := range pack.Species {
		if record.Code == "" || strings.ContainsAny(record.Code, "/\\") || !filepath.IsLocal(record.Code) ||
			record.Photo != "images/"+record.Code+".jpg" || record.ScientificName == "" ||
			record.AuthorName == "" || record.LicenseName == "" || record.PhotoURL == "" {
			skipped++
			continue
		}
		path := filepath.Join(dir, filepath.FromSlash(record.Photo))
		info, err := os.Lstat(path)
		if err != nil || !info.Mode().IsRegular() || info.Size() == 0 {
			skipped++
			continue
		}
		photo := packedPhoto{path: path, image: BirdImage{
			ScientificName: record.ScientificName, URL: record.PhotoURL, SourceProvider: aviCommonsProviderName,
			AuthorName: record.AuthorName, LicenseName: record.LicenseName, LicenseURL: record.LicenseURL,
		}}
		for _, name := range append(record.LookupNames, record.ScientificName) {
			key := strings.ToLower(strings.TrimSpace(name))
			if _, exists := c.regionalPhotos[key]; !exists && key != "" {
				c.regionalPhotos[key] = photo
			}
		}
	}
	if skipped != 0 {
		GetLogger().Warn("Skipped incomplete regional photos", logger.String("pack", dir), logger.Int("count", skipped))
	}
	return nil
}

func (c *ImageFileCache) regionalPhoto(name string) (packedPhoto, bool) {
	if c == nil || len(c.regionalPhotos) == 0 {
		return packedPhoto{}, false
	}
	photo, ok := c.regionalPhotos[strings.ToLower(strings.TrimSpace(name))]
	photo.image.ScientificName = name
	return photo, ok
}
