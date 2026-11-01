// Inventory adapter for the authentic, pinned Gitleaks detector library.
// No directory/File source: those silently skip paths, MIME types and archives.
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"time"

	"github.com/rs/zerolog"
	"github.com/spf13/viper"
	"github.com/zricethezav/gitleaks/v8/config"
	"github.com/zricethezav/gitleaks/v8/detect"
	"github.com/zricethezav/gitleaks/v8/logging"
	"github.com/zricethezav/gitleaks/v8/report"
	"golang.org/x/sys/unix"
)

const configSHA256 = "e163e53b9e7e8a8511e77271e2b323ed057759542a6d988258afe3a1fa329caf"
const schema = "gitleaks-inventory-v1"

type entry struct {
	Path   string `json:"path"`
	Size   int64  `json:"size"`
	SHA256 string `json:"sha256"`
}
type request struct {
	Schema string  `json:"schema"`
	Root   string  `json:"root"`
	Files  []entry `json:"files"`
}
type response struct {
	Schema         string           `json:"schema"`
	ConfigSHA256   string           `json:"config_sha256"`
	ManifestSHA256 string           `json:"manifest_sha256"`
	ScannedFiles   int              `json:"scanned_files"`
	ScannedBytes   int64            `json:"scanned_bytes"`
	Findings       []report.Finding `json:"findings"`
}

func digest(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func detectorConfig() (config.Config, error) {
	if digest([]byte(config.DefaultConfig)) != configSHA256 {
		return config.Config{}, errors.New("untrusted embedded detector config")
	}
	v := viper.New() // Never ambient config, candidate config, ignores or baseline.
	v.SetConfigType("toml")
	if err := v.ReadConfig(strings.NewReader(config.DefaultConfig)); err != nil {
		return config.Config{}, err
	}
	var vc config.ViperConfig
	if err := v.Unmarshal(&vc); err != nil {
		return config.Config{}, err
	}
	// Make ONLY exclusion-path predicates impossible. Do this BEFORE Translate:
	// changing exported Paths after Translate leaves its cached pathPat active.
	// A false predicate, not deleting the criterion, preserves AND semantics.
	const never = `\b\B`
	if vc.AllowList != nil && len(vc.AllowList.Paths) > 0 {
		vc.AllowList.Paths = []string{never}
	}
	for _, a := range vc.Allowlists {
		if len(a.Paths) > 0 {
			a.Paths = []string{never}
		}
	}
	for i := range vc.Rules {
		r := &vc.Rules[i]
		if r.AllowList != nil && len(r.AllowList.Paths) > 0 {
			r.AllowList.Paths = []string{never}
		}
		for _, a := range r.Allowlists {
			if len(a.Paths) > 0 {
				a.Paths = []string{never}
			}
		}
	}
	// Rule regexes, positive path predicates, entropy, keywords, required rules,
	// value regexes/stopwords and reporting rules are deliberately untouched.
	return vc.Translate()
}

func readEntry(root string, e entry) ([]byte, error) {
	if e.Path == "" || filepath.IsAbs(e.Path) || filepath.ToSlash(filepath.Clean(e.Path)) != e.Path ||
		e.Path == ".." || strings.HasPrefix(e.Path, "../") || e.Size < 0 || len(e.SHA256) != 64 {
		return nil, errors.New("invalid entry")
	}
	// Root and every ancestor are opened as directories with NOFOLLOW. Unlike
	// an O_NOFOLLOW on just the leaf, this cannot follow a replaced ancestor.
	fd, err := unix.Open(root, unix.O_RDONLY|unix.O_DIRECTORY|unix.O_NOFOLLOW|unix.O_CLOEXEC, 0)
	if err != nil {
		return nil, err
	}
	parts := strings.Split(e.Path, "/")
	for _, p := range parts[:len(parts)-1] {
		next, openErr := unix.Openat(fd, p, unix.O_RDONLY|unix.O_DIRECTORY|unix.O_NOFOLLOW|unix.O_CLOEXEC, 0)
		unix.Close(fd)
		if openErr != nil {
			return nil, openErr
		}
		fd = next
	}
	leaf, err := unix.Openat(fd, parts[len(parts)-1], unix.O_RDONLY|unix.O_NOFOLLOW|unix.O_NONBLOCK|unix.O_CLOEXEC, 0)
	unix.Close(fd)
	if err != nil {
		return nil, err
	}
	f := os.NewFile(uintptr(leaf), e.Path)
	defer f.Close()
	var before, after unix.Stat_t
	if err = unix.Fstat(leaf, &before); err != nil {
		return nil, err
	}
	if before.Mode&unix.S_IFMT != unix.S_IFREG || before.Size != e.Size {
		return nil, errors.New("entry identity mismatch")
	}
	data, err := io.ReadAll(io.LimitReader(f, e.Size+1))
	if err != nil {
		return nil, err
	}
	if err = unix.Fstat(leaf, &after); err != nil {
		return nil, err
	}
	stable := before.Dev == after.Dev && before.Ino == after.Ino && before.Mode == after.Mode &&
		before.Nlink == after.Nlink && before.Uid == after.Uid && before.Gid == after.Gid &&
		before.Size == after.Size && before.Mtim == after.Mtim && before.Ctim == after.Ctim
	// atime is not identity: our read itself may update it on a mutable fixture.
	if !stable || int64(len(data)) != e.Size || digest(data) != e.SHA256 {
		return nil, errors.New("entry byte mismatch")
	}
	return data, nil
}

func scan(ctx context.Context, raw []byte) (response, error) {
	var req request
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&req); err != nil {
		return response{}, err
	}
	if err := dec.Decode(new(any)); err != io.EOF {
		return response{}, errors.New("trailing request")
	}
	if req.Schema != schema || !filepath.IsAbs(req.Root) || filepath.Clean(req.Root) != req.Root {
		return response{}, errors.New("invalid request")
	}
	cfg, err := detectorConfig()
	if err != nil {
		return response{}, err
	}
	d := detect.NewDetectorContext(ctx, cfg)
	d.IgnoreGitleaksAllow = true
	d.MaxDecodeDepth = 5
	d.MaxTargetMegaBytes = 0
	out := response{Schema: schema, ConfigSHA256: configSHA256, ManifestSHA256: digest(raw), Findings: []report.Finding{}}
	previous := ""
	for _, e := range req.Files {
		if e.Path <= previous {
			return response{}, errors.New("duplicate or unsorted inventory")
		}
		previous = e.Path
		if err := ctx.Err(); err != nil {
			return response{}, err
		}
		data, err := readEntry(req.Root, e)
		if err != nil {
			return response{}, err
		}
		// Exactly one complete fragment per file: no transformed bytes, scanner
		// chunk gaps, file-boundary concatenation, path remapping or MIME skip.
		rows := d.DetectContext(ctx, detect.Fragment{Raw: string(data), FilePath: e.Path, StartLine: 1})
		if err := ctx.Err(); err != nil {
			return response{}, err
		}
		for i := range rows {
			// Fragment can contain the complete source; it is not report authority.
			rows[i].Fragment = nil
		}
		out.Findings = append(out.Findings, rows...)
		out.ScannedFiles++
		out.ScannedBytes += int64(len(data))
	}
	sort.Slice(out.Findings, func(i, j int) bool {
		a, b := out.Findings[i], out.Findings[j]
		if a.File != b.File {
			return a.File < b.File
		}
		if a.StartLine != b.StartLine {
			return a.StartLine < b.StartLine
		}
		if a.StartColumn != b.StartColumn {
			return a.StartColumn < b.StartColumn
		}
		return a.RuleID < b.RuleID
	})
	return out, nil
}

func main() {
	// No scanner diagnostic may print a finding value.
	logging.Logger = logging.Logger.Level(zerolog.Disabled)
	ctx, cancel := context.WithTimeout(context.Background(), 1700*time.Second)
	defer cancel()
	raw, err := io.ReadAll(io.LimitReader(os.Stdin, 128*1024*1024+1))
	if err == nil && len(raw) > 128*1024*1024 {
		err = errors.New("request too large")
	}
	var out response
	if err == nil {
		out, err = scan(ctx, raw)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "inventory_scan=fail")
		os.Exit(2)
	}
	if err = json.NewEncoder(os.Stdout).Encode(out); err != nil {
		os.Exit(2)
	}
	if len(out.Findings) > 0 {
		os.Exit(1)
	}
}
