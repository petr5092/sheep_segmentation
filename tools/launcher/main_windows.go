//go:build windows

package main

import (
	"archive/zip"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"syscall"
	"time"
	"unsafe"
)

var kernel = syscall.NewLazyDLL("kernel32.dll")
var user = syscall.NewLazyDLL("user32.dll")

func message(text string) {
	title, _ := syscall.UTF16PtrFromString("Sheep Segmentation")
	body, _ := syscall.UTF16PtrFromString(text)
	user.NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(body)), uintptr(unsafe.Pointer(title)), 0x00000040|0x00010000)
}
func acquire() (func(), error) {
	name, _ := syscall.UTF16PtrFromString("Local\\SheepSegmentation.Desktop.v1")
	handle, _, err := kernel.NewProc("CreateMutexW").Call(0, 0, uintptr(unsafe.Pointer(name)))
	if handle == 0 {
		return nil, fmt.Errorf("не удалось подготовить запуск: %v", err)
	}
	close := func() { kernel.NewProc("CloseHandle").Call(handle) }
	if err == syscall.Errno(183) {
		close()
		return nil, fmt.Errorf("программа уже запущена; откройте её окно на панели задач")
	}
	return close, nil
}
func launch() error {
	release, err := acquire()
	if err != nil {
		return err
	}
	defer release()
	local := os.Getenv("LOCALAPPDATA")
	if local == "" || !filepath.IsAbs(local) {
		return fmt.Errorf("не найдена личная папка LocalAppData")
	}
	base := filepath.Join(local, "SheepSegmentation")
	if err = safeDirectories(base); err != nil {
		return err
	}
	executable, err := os.Executable()
	if err != nil {
		return err
	}
	file, z, err := readPayload(executable)
	if err != nil {
		return err
	}
	defer file.Close()
	bundle, err := prepareWithProgress(base, z)
	if err != nil {
		return err
	}
	command := exec.Command(filepath.Join(bundle, "SheepSegmentation.exe"))
	command.Dir = base
	command.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x08000000}
	if err = command.Run(); err != nil {
		return fmt.Errorf("редактор завершился с ошибкой. Попробуйте запустить программу ещё раз.\n%w", err)
	}
	return nil
}
func main() {
	if err := launch(); err != nil {
		message("Не удалось запустить Sheep Segmentation.\n\n" + err.Error())
		os.Exit(1)
	}
}

// Extraction runs while the launcher's small native window remains responsive.
func prepareWithProgress(base string, z *zip.Reader) (string, error) {
	target := filepath.Join(base, "runtime", payloadSHA[:24])
	if err := verifyCache(target, z); err == nil {
		return filepath.Join(target, "SheepSegmentation"), nil
	}
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	class, _ := syscall.UTF16PtrFromString("STATIC")
	text, _ := syscall.UTF16PtrFromString("Подготовка Sheep Segmentation… Подождите, пожалуйста.")
	window, _, _ := user.NewProc("CreateWindowExW").Call(0, uintptr(unsafe.Pointer(class)), uintptr(unsafe.Pointer(text)), 0x10c00001, 120, 120, 600, 110, 0, 0, 0, 0)
	if window != 0 {
		user.NewProc("UpdateWindow").Call(window)
		defer user.NewProc("DestroyWindow").Call(window)
	}
	type result struct {
		path string
		err  error
	}
	done := make(chan result, 1)
	go func() { p, e := prepareCache(base, z, payloadSHA); done <- result{p, e} }()
	type point struct{ X, Y int32 }
	type msg struct {
		Window         uintptr
		Message        uint32
		WParam, LParam uintptr
		Time           uint32
		Point          point
		Private        uint32
	}
	var m msg
	for {
		select {
		case r := <-done:
			return r.path, r.err
		default:
		}
		for {
			ok, _, _ := user.NewProc("PeekMessageW").Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0, 1)
			if ok == 0 {
				break
			}
			user.NewProc("TranslateMessage").Call(uintptr(unsafe.Pointer(&m)))
			user.NewProc("DispatchMessageW").Call(uintptr(unsafe.Pointer(&m)))
		}
		time.Sleep(25 * time.Millisecond)
	}
}
