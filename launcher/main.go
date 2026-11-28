// SPDX-License-Identifier: MPL-2.0
package main

import (
	"fmt"
	"os"
	"path/filepath"
	"syscall"
)

func launch() error {
	self, err := os.Executable()
	if err != nil {
		return err
	}
	home, err := os.UserHomeDir()
	if err != nil {
		return err
	}
	profile := filepath.Join(home, "Library", "Application Support", "Sova", "Profile")
	if err := os.MkdirAll(profile, 0700); err != nil {
		return err
	}
	engine := filepath.Join(filepath.Dir(self), "thunderbird")
	args := []string{engine, "-profile", profile}
	args = append(args, os.Args[1:]...)
	return syscall.Exec(engine, args, os.Environ())
}

func main() {
	if err := launch(); err != nil {
		fmt.Fprintln(os.Stderr, "Sova:", err)
		os.Exit(1)
	}
}
