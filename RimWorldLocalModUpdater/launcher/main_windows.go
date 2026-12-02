package main

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"unsafe"
)

const createNoWindow = 0x08000000

var english bool

func local(korean, translated string) string {
	if english {
		return translated
	}
	return korean
}

func runtimeFolder() string {
	isWow64Process2 := syscall.NewLazyDLL("kernel32.dll").NewProc("IsWow64Process2")
	if isWow64Process2.Find() == nil {
		var processMachine, nativeMachine uint16
		ok, _, _ := isWow64Process2.Call(
			^uintptr(0),
			uintptr(unsafe.Pointer(&processMachine)),
			uintptr(unsafe.Pointer(&nativeMachine)),
		)
		if ok != 0 {
			switch nativeMachine {
			case 0x8664:
				return "amd64"
			case 0xaa64:
				return "arm64"
			case 0x014c:
				return "win32"
			}
		}
	}

	architecture := os.Getenv("PROCESSOR_ARCHITEW6432")
	if architecture == "" {
		architecture = os.Getenv("PROCESSOR_ARCHITECTURE")
	}
	switch strings.ToUpper(architecture) {
	case "AMD64":
		return "amd64"
	case "ARM64":
		return "arm64"
	case "X86":
		return "win32"
	default:
		return ""
	}
}

func run(root string) error {
	architecture := runtimeFolder()
	if architecture == "" {
		return fmt.Errorf("%s", local("지원하는 Windows CPU 유형을 확인할 수 없습니다.",
			"Could not identify a supported Windows CPU architecture."))
	}
	python := filepath.Join(root, "runtime", architecture, "python.exe")
	updater := filepath.Join(root, "updater.pyw")
	for _, path := range []string{python, updater} {
		info, err := os.Stat(path)
		if err != nil || info.IsDir() {
			return fmt.Errorf(local("ZIP 전체를 압축 해제한 뒤 Run-Updater.exe를 실행하세요.\n필요한 파일: %s",
				"Extract the entire ZIP before starting Run-Updater.exe.\nRequired file: %s"),
				path)
		}
	}

	os.Unsetenv("TCL_LIBRARY")
	os.Unsetenv("TK_LIBRARY")
	command := exec.Command(python, "-B", "-X", "utf8", updater)
	command.Dir = root
	command.SysProcAttr = &syscall.SysProcAttr{CreationFlags: createNoWindow}
	output, err := command.CombinedOutput()
	if err != nil {
		detail := strings.TrimSpace(string(output))
		if detail == "" {
			return fmt.Errorf(local("업데이터를 실행할 수 없습니다.\n%w", "Could not start the updater.\n%w"), err)
		}
		lines := strings.Split(detail, "\n")
		if len(lines) > 12 {
			detail = strings.Join(lines[len(lines)-12:], "\n")
		}
		return fmt.Errorf(local("업데이터를 실행할 수 없습니다.\n\n%s", "Could not start the updater.\n\n%s"), detail)
	}
	return nil
}

func main() {
	launcher, err := os.Executable()
	if err == nil {
		root := filepath.Dir(launcher)
		if saved, readError := os.ReadFile(filepath.Join(root, "UserData", "language.txt")); readError == nil {
			english = strings.TrimSpace(string(saved)) == "en"
		}
		err = run(root)
	} else {
		err = fmt.Errorf("실행 파일의 위치를 확인할 수 없습니다.\n%w", err)
	}
	if err != nil {
		messageBox := syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW")
		title, _ := syscall.UTF16PtrFromString(local("림월드 로컬 모드 업데이터", "RimWorld Local Mod Updater"))
		text, _ := syscall.UTF16PtrFromString(strings.ReplaceAll(err.Error(), "\x00", ""))
		messageBox.Call(0, uintptr(unsafe.Pointer(text)), uintptr(unsafe.Pointer(title)), 0x10)
		os.Exit(1)
	}
}
