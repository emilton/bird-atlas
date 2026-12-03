package imageprovider

import (
	"context"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"github.com/tphakala/birdnet-go/internal/conf"
	"github.com/tphakala/birdnet-go/internal/conf/conftest"
)

func TestRegionalPhotoPacks(t *testing.T) {
	previous := conf.GetSettings()
	conftest.SetTestSettings(conftest.NewTestSettings().Build())
	t.Cleanup(func() { conftest.SetTestSettings(previous) })
	t.Chdir(t.TempDir())
	const name = "Setophaga aestiva"
	const alias = "Setophaga petechia"
	const jpg = "regional-packs/test-region/images/yelwar.jpg"
	require.NoError(t, os.MkdirAll(filepath.Dir(jpg), 0o755))
	require.NoError(t, os.WriteFile(jpg, []byte("local fixture"), 0o644))
	old := time.Now().Add(-365 * 24 * time.Hour)
	require.NoError(t, os.Chtimes(jpg, old, old))
	manifest := `{"version":1,"species":[{"scientificName":"Setophaga aestiva","lookupNames":["Setophaga petechia"],"code":"yelwar","photo":"images/yelwar.jpg","photoURL":"https://static.avicommons.org/example.jpg","authorName":"Photographer","licenseName":"CC BY","licenseURL":"https://creativecommons.org/licenses/by/"}]}`
	require.NoError(t, os.WriteFile("regional-packs/test-region/species.json", []byte(manifest), 0o644))
	for _, mode := range []string{"true", "false"} {
		t.Run(mode, func(t *testing.T) {
			t.Setenv("BIRDNET_IMAGE_PACKS_ONLY", mode)
			cache := InitCache("wikimedia", nil, nil, nil)
			t.Cleanup(func() { require.NoError(t, cache.Close()) })
			for _, key := range []string{name, alias} {
				image, found, negative := cache.GetCached(key)
				require.True(t, found)
				assert.False(t, negative)
				assert.Equal(t, "Photographer", image.AuthorName)
				assert.Equal(t, key, image.ScientificName)
				resolved, err := cache.GetWithContext(context.Background(), key)
				require.NoError(t, err)
				assert.Equal(t, image, resolved)
				assert.True(t, cache.PrefetchAsync(key))
				path, contentType, fresh, err := cache.fileCache.Get(image.SourceProvider, key)
				require.NoError(t, err)
				assert.Equal(t, filepath.FromSlash(jpg), path)
				assert.True(t, fresh)
				assert.Equal(t, "image/jpeg", contentType)
			}
			_, found, negative := cache.GetCached("missing")
			assert.False(t, found)
			assert.Equal(t, mode == "true", negative)
			if mode == "true" {
				assert.False(t, cache.PrefetchAsync("missing"))
				_, err := cache.GetWithContext(context.Background(), "missing")
				require.ErrorIs(t, err, ErrImageNotFound)
			}
		})
	}
}
