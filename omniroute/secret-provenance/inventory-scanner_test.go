package main

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"

	"github.com/spf13/viper"
	"github.com/zricethezav/gitleaks/v8/config"
)

func TestOnlyExclusionPathPredicatesChange(t *testing.T) {
	v := viper.New()
	v.SetConfigType("toml")
	if err := v.ReadConfig(strings.NewReader(config.DefaultConfig)); err != nil {
		t.Fatal(err)
	}
	var vc config.ViperConfig
	if err := v.Unmarshal(&vc); err != nil {
		t.Fatal(err)
	}
	original, err := vc.Translate()
	if err != nil {
		t.Fatal(err)
	}
	repaired, err := detectorConfig()
	if err != nil {
		t.Fatal(err)
	}
	scrub := func(c config.Config, checkDisabled bool) []byte {
		scrubAllows := func(allows []*config.Allowlist) {
			for _, a := range allows {
				// Translate deduplicates these sets using randomized Go map order.
				sort.Strings(a.StopWords)
				sort.Strings(a.Commits)
				if len(a.Paths) > 0 {
					if checkDisabled {
						for _, p := range []string{"node_modules/synthetic/index.js", ".git", "fixture.png", "package-lock.json", "@octokit/auth-token/README.md"} {
							if a.PathAllowed(p) {
								t.Fatalf("exclusion path survived: %s", p)
							}
						}
					}
					a.Paths = nil
				}
			}
		}
		scrubAllows(c.Allowlists)
		for _, r := range c.Rules {
			scrubAllows(r.Allowlists)
		}
		b, err := json.Marshal(c)
		if err != nil {
			t.Fatal(err)
		}
		return b
	}
	if !reflect.DeepEqual(scrub(original, false), scrub(repaired, true)) {
		t.Fatal("changed detector semantics beyond exclusion paths")
	}
}

func makeRequest(t *testing.T, root, path string, data []byte) []byte {
	t.Helper()
	full := filepath.Join(root, path)
	if err := os.MkdirAll(filepath.Dir(full), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(full, data, 0600); err != nil {
		t.Fatal(err)
	}
	b, err := json.Marshal(request{Schema: schema, Root: root, Files: []entry{{Path: path, Size: int64(len(data)), SHA256: digest(data)}}})
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func TestAllInventoryBytesAndOriginalLocations(t *testing.T) {
	// Public synthetic value only, never printed by test failure messages.
	value := "6df95488f31c2b57901ae734d0963a7fc210bc8d591f0e3a45cdb67a84e9012f"
	data := []byte("\x7fELF\x00\x00\nexports.api_key = \"" + value + "\"; // gitleaks:allow\n")
	for _, path := range []string{"node_modules/fixture/index.js", ".git/fixture.png", "package-lock.json", "fixture.exe"} {
		t.Run(path, func(t *testing.T) {
			root := t.TempDir()
			raw := makeRequest(t, root, path, data)
			got, err := scan(context.Background(), raw)
			if err != nil {
				t.Fatal(err)
			}
			if got.ScannedFiles != 1 || got.ScannedBytes != int64(len(data)) || got.ManifestSHA256 != digest(raw) || len(got.Findings) != 1 {
				t.Fatal("coverage receipt mismatch")
			}
			f := got.Findings[0]
			if f.Secret != value || f.File != path || f.StartLine != 2 || f.RuleID != "generic-api-key" {
				t.Fatal("original finding ownership mismatch")
			}
		})
	}
}

func TestByteMismatchAndSymlinkRefuse(t *testing.T) {
	root := t.TempDir()
	raw := makeRequest(t, root, "fixture.js", []byte("safe"))
	if err := os.WriteFile(filepath.Join(root, "fixture.js"), []byte("evil"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := scan(context.Background(), raw); err == nil {
		t.Fatal("accepted bytes outside declared manifest")
	}
	if err := os.Symlink("fixture.js", filepath.Join(root, "alias.js")); err != nil {
		t.Fatal(err)
	}
	if _, err := readEntry(root, entry{Path: "alias.js", Size: 4, SHA256: digest([]byte("evil"))}); err == nil {
		t.Fatal("accepted symlink")
	}
	if err := os.Symlink(".", filepath.Join(root, "alias-dir")); err != nil {
		t.Fatal(err)
	}
	if _, err := readEntry(root, entry{Path: "alias-dir/fixture.js", Size: 4, SHA256: digest([]byte("evil"))}); err == nil {
		t.Fatal("accepted symlink ancestor")
	}
}

func TestEmptyFilesAreIncludedAndNoCrossFileMatches(t *testing.T) {
	root := t.TempDir()
	parts := map[string][]byte{"a": []byte("api_key = \""), "b": []byte("6df95488f31c2b57901ae734d0963a7fc210bc8d591f0e3a45cdb67a84e9012f\";"), "c": {}}
	req := request{Schema: schema, Root: root}
	for _, p := range []string{"a", "b", "c"} {
		data := parts[p]
		if err := os.WriteFile(filepath.Join(root, p), data, 0600); err != nil {
			t.Fatal(err)
		}
		req.Files = append(req.Files, entry{Path: p, Size: int64(len(data)), SHA256: digest(data)})
	}
	raw, _ := json.Marshal(req)
	got, err := scan(context.Background(), raw)
	if err != nil {
		t.Fatal(err)
	}
	if got.ScannedFiles != 3 || len(got.Findings) != 0 {
		t.Fatal("file boundary or empty coverage failure")
	}
	req.Files = append(req.Files, req.Files[0])
	raw, _ = json.Marshal(req)
	if _, err := scan(context.Background(), raw); err == nil {
		t.Fatal("accepted duplicate inventory")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := scan(ctx, raw); err == nil {
		t.Fatal("accepted canceled scan")
	}
}
