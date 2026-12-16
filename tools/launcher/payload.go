package main

import (
	"archive/zip"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"path"
	"path/filepath"
	"strconv"
	"strings"
)

var payloadSHA, payloadSize string

const maxExpanded = uint64(4 << 30)

func readPayload(executable string) (*os.File, *zip.Reader, error) {
	size, err := strconv.ParseInt(payloadSize, 10, 64)
	if err != nil || size <= 0 {
		return nil, nil, errors.New("неверный размер встроенного архива")
	}
	expected, err := hex.DecodeString(payloadSHA)
	if err != nil || len(expected) != 32 {
		return nil, nil, errors.New("неверная контрольная сумма сборки")
	}
	file, err := os.Open(executable)
	if err != nil {
		return nil, nil, err
	}
	fail := func(err error) (*os.File, *zip.Reader, error) { file.Close(); return nil, nil, err }
	info, err := file.Stat()
	if err != nil {
		return fail(err)
	}
	if info.Size() <= size {
		return fail(errors.New("встроенный архив повреждён"))
	}
	section := io.NewSectionReader(file, info.Size()-size, size)
	h := sha256.New()
	if _, err = io.Copy(h, section); err != nil {
		return fail(err)
	}
	if hex.EncodeToString(h.Sum(nil)) != strings.ToLower(payloadSHA) {
		return fail(errors.New("контрольная сумма встроенного архива не совпадает"))
	}
	z, err := zip.NewReader(io.NewSectionReader(file, info.Size()-size, size), size)
	if err != nil {
		return fail(err)
	}
	if err = validateArchive(z); err != nil {
		return fail(err)
	}
	return file, z, nil
}

func validateArchive(z *zip.Reader) error {
	if len(z.File) == 0 || len(z.File) > 30000 {
		return errors.New("неверное количество файлов")
	}
	kinds := map[string]bool{}
	explicit := map[string]bool{}
	spellings := map[string]string{}
	var total uint64
	for _, f := range z.File {
		name := strings.TrimSuffix(f.Name, "/")
		if name == "" || strings.ContainsAny(name, "\\:\x00") || path.Clean(name) != name || strings.HasPrefix(name, "/") || !(name == "SheepSegmentation" || strings.HasPrefix(name, "SheepSegmentation/")) {
			return fmt.Errorf("неверный путь в архиве: %q", f.Name)
		}
		parts := strings.Split(name, "/")
		for _, part := range parts {
			if part == "." || part == ".." || strings.TrimRight(part, " .") != part || strings.ContainsAny(part, "<>\"|?*") {
				return errors.New("недопустимое имя файла")
			}
			for _, r := range part {
				if r < 32 {
					return errors.New("недопустимое имя файла")
				}
			}
			base := strings.ToUpper(strings.Split(part, ".")[0])
			if base == "CON" || base == "PRN" || base == "AUX" || base == "NUL" || base == "CONIN$" || base == "CONOUT$" || (len(base) == 4 && (strings.HasPrefix(base, "COM") || strings.HasPrefix(base, "LPT")) && base[3] >= '0' && base[3] <= '9') {
				return errors.New("зарезервированное имя Windows")
			}
		}
		if f.Mode()&os.ModeSymlink != 0 || (!f.FileInfo().IsDir() && !f.Mode().IsRegular()) {
			return errors.New("ссылки в архиве не поддерживаются")
		}
		for p := name; p != "."; p = path.Dir(p) {
			key := strings.ToLower(p)
			if old, ok := spellings[key]; ok && old != p {
				return errors.New("пути отличаются только регистром")
			}
			spellings[key] = p
		}
		key := strings.ToLower(name)
		if explicit[key] {
			return errors.New("повторяющийся путь в архиве")
		}
		explicit[key] = true
		dir := f.FileInfo().IsDir()
		if old, ok := kinds[key]; ok && old != dir {
			return errors.New("конфликт файла и каталога")
		}
		kinds[key] = dir
		for p := path.Dir(key); p != "."; p = path.Dir(p) {
			if old, ok := kinds[p]; ok && !old {
				return errors.New("файл используется как каталог")
			}
			kinds[p] = true
		}
		if f.UncompressedSize64 > maxExpanded-total {
			return errors.New("слишком большой архив")
		}
		total += f.UncompressedSize64
	}
	for _, required := range []string{"sheepsegmentation/sheepsegmentation.exe", "sheepsegmentation/python/pythonw.exe", "sheepsegmentation/demo/project.json"} {
		if isDir, ok := kinds[required]; !ok || isDir {
			return fmt.Errorf("в сборке отсутствует %s", required)
		}
	}
	return nil
}

func safeDirectories(dir string) error {
	dir, err := filepath.Abs(dir)
	if err != nil {
		return err
	}
	parent := filepath.Dir(dir)
	if parent != dir {
		if err = safeDirectories(parent); err != nil {
			return err
		}
	}
	info, err := os.Lstat(dir)
	if os.IsNotExist(err) {
		return os.Mkdir(dir, 0700)
	}
	if err != nil {
		return err
	}
	if !info.IsDir() || info.Mode()&os.ModeSymlink != 0 {
		return fmt.Errorf("небезопасный каталог %s", dir)
	}
	return nil
}

func checkedExisting(root string) error {
	root, err := filepath.Abs(root)
	if err != nil {
		return err
	}
	parent := filepath.Dir(root)
	if parent != root {
		if err = checkedExisting(parent); err != nil {
			return err
		}
	}
	info, err := os.Lstat(root)
	if err != nil {
		return err
	}
	if !info.IsDir() || info.Mode()&os.ModeSymlink != 0 {
		return errors.New("небезопасный каталог кеша")
	}
	return nil
}

func localFile(root, name string) (string, error) {
	target := filepath.Join(root, filepath.FromSlash(name))
	if err := safeDirectories(filepath.Dir(target)); err != nil {
		return "", err
	}
	info, err := os.Lstat(target)
	if err == nil && (!info.Mode().IsRegular() || info.Mode()&os.ModeSymlink != 0) {
		return "", errors.New("небезопасный файл в кеше")
	}
	if err != nil && !os.IsNotExist(err) {
		return "", err
	}
	return target, nil
}

func verifyCache(root string, z *zip.Reader) error {
	if err := checkedExisting(root); err != nil {
		return err
	}
	allowed := map[string]bool{}
	for _, f := range z.File {
		for p := strings.TrimSuffix(f.Name, "/"); p != "."; p = path.Dir(p) {
			allowed[filepath.FromSlash(p)] = true
		}
	}
	if err := filepath.WalkDir(root, func(p string, d os.DirEntry, e error) error {
		if e != nil {
			return e
		}
		if p == root {
			return nil
		}
		rel, e := filepath.Rel(root, p)
		if e != nil {
			return e
		}
		if !allowed[rel] || d.Type()&os.ModeSymlink != 0 {
			return errors.New("в кеше найдены посторонние файлы")
		}
		return nil
	}); err != nil {
		return err
	}
	for _, f := range z.File {
		if f.FileInfo().IsDir() {
			continue
		}
		target := filepath.Join(root, filepath.FromSlash(f.Name))
		actual, err := os.Open(target)
		if err != nil {
			return err
		}
		info, err := actual.Stat()
		if err != nil {
			actual.Close()
			return err
		}
		if uint64(info.Size()) != f.UncompressedSize64 {
			actual.Close()
			return errors.New("размер файла кеша изменился")
		}
		expected, err := f.Open()
		if err != nil {
			actual.Close()
			return err
		}
		a, b := sha256.New(), sha256.New()
		_, errA := io.Copy(a, actual)
		_, errB := io.Copy(b, expected)
		actual.Close()
		expected.Close()
		if errA != nil {
			return errA
		}
		if errB != nil {
			return errB
		}
		if hex.EncodeToString(a.Sum(nil)) != hex.EncodeToString(b.Sum(nil)) {
			return errors.New("файл кеша повреждён")
		}
	}
	return nil
}

func prepareCache(base string, z *zip.Reader, digest string) (string, error) {
	if len(digest) != 64 {
		return "", errors.New("неверный идентификатор сборки")
	}
	if _, err := hex.DecodeString(digest); err != nil {
		return "", err
	}
	parent := filepath.Join(base, "runtime")
	if err := safeDirectories(parent); err != nil {
		return "", err
	}
	target := filepath.Join(parent, digest[:24])
	if err := verifyCache(target, z); err == nil {
		return filepath.Join(target, "SheepSegmentation"), nil
	}
	stage, err := os.MkdirTemp(parent, ".preparing-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(stage)
	for _, f := range z.File {
		if f.FileInfo().IsDir() {
			if err = safeDirectories(filepath.Join(stage, filepath.FromSlash(f.Name))); err != nil {
				return "", err
			}
			continue
		}
		file, err := localFile(stage, f.Name)
		if err != nil {
			return "", err
		}
		output, err := os.OpenFile(file, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
		if err != nil {
			return "", err
		}
		input, err := f.Open()
		if err != nil {
			output.Close()
			return "", err
		}
		_, copyErr := io.Copy(output, input)
		input.Close()
		closeErr := output.Close()
		if copyErr != nil {
			return "", copyErr
		}
		if closeErr != nil {
			return "", closeErr
		}
	}
	if err = verifyCache(stage, z); err != nil {
		return "", err
	}
	// Only this build's immutable cache is replaced. User projects live outside runtime.
	info, err := os.Lstat(target)
	if err == nil {
		if !info.IsDir() || info.Mode()&os.ModeSymlink != 0 {
			return "", errors.New("небезопасный каталог кеша")
		}
		recovered := filepath.Join(base, "Recovered runtime")
		if err := safeDirectories(recovered); err != nil {
			return "", err
		}
		old, err := os.MkdirTemp(recovered, "build-"+digest[:24]+"-")
		if err != nil {
			return "", err
		}
		if err = os.Remove(old); err != nil {
			return "", err
		}
		if err = os.Rename(target, old); err != nil {
			return "", err
		}
		if err = os.Rename(stage, target); err != nil {
			os.Rename(old, target)
			return "", err
		}
		// Keep the previous directory for recovery of unexpected user files.
	} else if os.IsNotExist(err) {
		if err = os.Rename(stage, target); err != nil {
			return "", err
		}
	} else {
		return "", err
	}
	return filepath.Join(target, "SheepSegmentation"), nil
}
