package main

import (
	"archive/zip"
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"strconv"
	"testing"
)

func archiveFor(t *testing.T, extra string) *zip.Reader {
	t.Helper()
	var b bytes.Buffer
	w := zip.NewWriter(&b)
	for _, name := range []string{"SheepSegmentation/SheepSegmentation.exe", "SheepSegmentation/python/pythonw.exe", "SheepSegmentation/demo/project.json", extra} {
		if name == "" {
			continue
		}
		f, err := w.Create(name)
		if err != nil {
			t.Fatal(err)
		}
		f.Write([]byte("fixture"))
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	z, err := zip.NewReader(bytes.NewReader(b.Bytes()), int64(b.Len()))
	if err != nil {
		t.Fatal(err)
	}
	return z
}
func TestArchiveRejectsUnsafeWindowsPaths(t *testing.T) {
	for _, name := range []string{"../outside", "SheepSegmentation/../outside", "SheepSegmentation/CON.txt", "SheepSegmentation/a/../b", "SheepSegmentation/a.", "SheepSegmentation/a:b", "SheepSegmentation\\x", "SheepSegmentation/PYTHON/pythonw.exe", "SheepSegmentation/PYTHON/another.exe", "SheepSegmentation/python/pythonw.exe/file"} {
		t.Run(name, func(t *testing.T) {
			if validateArchive(archiveFor(t, name)) == nil {
				t.Fatal("unsafe name accepted")
			}
		})
	}
}
func TestCacheRepairsCorruptionWithoutChangingProjects(t *testing.T) {
	z := archiveFor(t, "")
	if err := validateArchive(z); err != nil {
		t.Fatal(err)
	}
	base := t.TempDir()
	project := filepath.Join(base, "Projects", "my.json")
	if err := os.MkdirAll(filepath.Dir(project), 0700); err != nil {
		t.Fatal(err)
	}
	os.WriteFile(project, []byte("user edits"), 0600)
	digest := sha256.Sum256([]byte("fixture"))
	id := hex.EncodeToString(digest[:])
	bundle, err := prepareCache(base, z, id)
	if err != nil {
		t.Fatal(err)
	}
	target := filepath.Dir(bundle)
	if err = verifyCache(target, z); err != nil {
		t.Fatal(err)
	}
	f := filepath.Join(bundle, "python", "pythonw.exe")
	info, err := os.Stat(f)
	if err != nil {
		t.Fatal(err)
	}
	again, err := prepareCache(base, z, id)
	if err != nil || again != bundle {
		t.Fatal(again, err)
	}
	after, _ := os.Stat(f)
	if !after.ModTime().Equal(info.ModTime()) {
		t.Fatal("unchanged cache replaced")
	}
	os.WriteFile(f, []byte("corrupt"), 0600)
	if verifyCache(target, z) == nil {
		t.Fatal("corruption not detected")
	}
	if _, err = prepareCache(base, z, id); err != nil {
		t.Fatal(err)
	}
	if err = verifyCache(target, z); err != nil {
		t.Fatal(err)
	}
	injected := filepath.Join(bundle, "python", "sitecustomize.py")
	os.WriteFile(injected, []byte("untrusted"), 0600)
	if verifyCache(target, z) == nil {
		t.Fatal("extra file not detected")
	}
	if _, err = prepareCache(base, z, id); err != nil {
		t.Fatal(err)
	}
	if _, err = os.Stat(injected); !os.IsNotExist(err) {
		t.Fatal("extra file remains in active cache")
	}
	recovered, _ := filepath.Glob(filepath.Join(base, "Recovered runtime", "build-*", "SheepSegmentation", "python", "sitecustomize.py"))
	if len(recovered) != 1 {
		t.Fatal("unexpected user file not preserved")
	}
	if data, _ := os.ReadFile(recovered[0]); string(data) != "untrusted" {
		t.Fatal("recovered contents differ")
	}
	if b, _ := os.ReadFile(project); string(b) != "user edits" {
		t.Fatal("user project changed")
	}
}
func TestSymlinkCacheIsRejected(t *testing.T) {
	base := t.TempDir()
	outside := t.TempDir()
	if err := os.Symlink(outside, filepath.Join(base, "runtime")); err != nil {
		t.Skip(err)
	}
	h := sha256.Sum256([]byte("symlink"))
	if _, err := prepareCache(base, archiveFor(t, ""), hex.EncodeToString(h[:])); err == nil {
		t.Fatal("cache symlink accepted")
	}
	entries, err := os.ReadDir(outside)
	if err != nil || len(entries) != 0 {
		t.Fatal("symlink target modified")
	}
}

func TestAppendedPayloadHashAndTruncation(t *testing.T) {
	z := archiveFor(t, "")
	var buffer bytes.Buffer
	w := zip.NewWriter(&buffer)
	for _, f := range z.File {
		input, _ := f.Open()
		data := make([]byte, f.UncompressedSize64)
		input.Read(data)
		input.Close()
		output, _ := w.Create(f.Name)
		output.Write(data)
	}
	w.Close()
	file := filepath.Join(t.TempDir(), "bundle.exe")
	body := append([]byte("fake native launcher prefix"), buffer.Bytes()...)
	if err := os.WriteFile(file, body, 0600); err != nil {
		t.Fatal(err)
	}
	previousSHA, previousSize := payloadSHA, payloadSize
	defer func() { payloadSHA, payloadSize = previousSHA, previousSize }()
	sum := sha256.Sum256(buffer.Bytes())
	payloadSHA = hex.EncodeToString(sum[:])
	payloadSize = strconv.Itoa(buffer.Len())
	f, archive, err := readPayload(file)
	if err != nil {
		t.Fatal(err)
	}
	f.Close()
	if len(archive.File) != 3 {
		t.Fatal("wrong archive")
	}
	body[len(body)-1] ^= 1
	os.WriteFile(file, body, 0600)
	if f, _, err = readPayload(file); err == nil {
		f.Close()
		t.Fatal("corruption accepted")
	}
	os.WriteFile(file, body[:8], 0600)
	if f, _, err = readPayload(file); err == nil {
		f.Close()
		t.Fatal("truncated file accepted")
	}
}

func TestRealExecutablePayload(t *testing.T) {
	file, sha, size := os.Getenv("SHEEP_TEST_EXE"), os.Getenv("SHEEP_TEST_SHA"), os.Getenv("SHEEP_TEST_SIZE")
	if file == "" || sha == "" || size == "" {
		t.Skip("set SHEEP_TEST_EXE, SHEEP_TEST_SHA and SHEEP_TEST_SIZE to inspect a built EXE")
	}
	previousSHA, previousSize := payloadSHA, payloadSize
	defer func() { payloadSHA, payloadSize = previousSHA, previousSize }()
	payloadSHA, payloadSize = sha, size
	f, z, err := readPayload(file)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	base := t.TempDir()
	bundle, err := prepareCache(base, z, sha)
	if err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(filepath.Join(bundle, "demo", "project.json"))
	if err != nil {
		t.Fatal(err)
	}
	var project struct {
		Version int                      `json:"version"`
		Size    int                      `json:"size"`
		Frames  []map[string]interface{} `json:"frames"`
	}
	if err = json.Unmarshal(data, &project); err != nil {
		t.Fatal(err)
	}
	if project.Version != 1 || project.Size != 1024 || len(project.Frames) == 0 {
		t.Fatal("unexpected demo manifest")
	}
	for _, frame := range project.Frames {
		for _, key := range []string{"original", "fixed", "annotation"} {
			relative, ok := frame[key].(string)
			if !ok {
				t.Fatal("missing demo path", key)
			}
			info, err := os.Stat(filepath.Join(bundle, "demo", filepath.FromSlash(relative)))
			if err != nil || !info.Mode().IsRegular() {
				t.Fatal("missing demo file", relative, err)
			}
		}
	}
	python := filepath.Join(bundle, "python", "pythonw.exe")
	info, err := os.Stat(python)
	if err != nil || info.Size() < 1000 {
		t.Fatal("missing Windows Python", err)
	}
	again, err := prepareCache(base, z, sha)
	if err != nil || again != bundle {
		t.Fatal("cache not reused", err)
	}
	after, err := os.Stat(python)
	if err != nil || !after.ModTime().Equal(info.ModTime()) {
		t.Fatal("Python replaced on second launch", err)
	}
}

func TestVerificationDoesNotCreateCache(t *testing.T) {
	root := filepath.Join(t.TempDir(), "runtime", "not-yet-created")
	if verifyCache(root, archiveFor(t, "")) == nil {
		t.Fatal("missing cache accepted")
	}
	if _, err := os.Lstat(filepath.Dir(root)); !os.IsNotExist(err) {
		t.Fatal("verification created runtime directory")
	}
}
