// Windows x64 portable launcher. Keep the console open for server diagnostics.
package main

import (
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
)

func launch() error {
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	root := filepath.Join(filepath.Dir(exe), "runtime")
	cmd := exec.Command(filepath.Join(root, "python.exe"), append([]string{"-X", "utf8", "-B", filepath.Join(root, "run_workbench.py")}, os.Args[1:]...)...)
	cmd.Dir = root
	cmd.Stdin, cmd.Stdout, cmd.Stderr = os.Stdin, os.Stdout, os.Stderr
	interrupts := make(chan os.Signal, 1)
	signal.Notify(interrupts, os.Interrupt)
	defer signal.Stop(interrupts)
	fmt.Println("Mimari Atolyesi 1.0.2  |  Ctrl+C: Durdur")
	err = cmd.Run()
	select {
	case <-interrupts:
		return nil
	default:
		return err
	}
}
func main() {
	if err := launch(); err != nil {
		fmt.Println(err, "\nZIP dosyasinin tamamini yazilabilir bir klasore cikarin. Kapatmak icin Enter.")
		fmt.Scanln()
		os.Exit(1)
	}
}
