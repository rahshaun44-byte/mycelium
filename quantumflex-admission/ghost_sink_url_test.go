package main

import "testing"

func TestGhostSinkDefaultsToLoopback(t *testing.T) {
	t.Setenv("QF_GHOST_SINK_URL", "")
	if got := NewGatekeeper("p.wasm").ghostNodeIP; got != "http://127.0.0.1:19443/v1/sink/anomaly" {
		t.Fatalf("default ghost sink = %q, want loopback :19443", got)
	}
}

func TestGhostSinkOverrideMustStayOnLoopback(t *testing.T) {
	cases := map[string]string{
		"http://127.0.0.1:20000/v1/sink/anomaly": "http://127.0.0.1:20000/v1/sink/anomaly",
		"http://[::1]:19443/v1/sink/anomaly":     "http://[::1]:19443/v1/sink/anomaly",
		"http://localhost:19443/v1/sink/anomaly": "http://localhost:19443/v1/sink/anomaly",
		// Anything off-host is refused and falls back to the loopback default.
		"http://10.88.0.50:19443/v1/sink/anomaly": "http://127.0.0.1:19443/v1/sink/anomaly",
		"https://evil.example/v1/sink/anomaly":    "http://127.0.0.1:19443/v1/sink/anomaly",
		"http://127.0.0.1.evil.example:19443/x":   "http://127.0.0.1:19443/v1/sink/anomaly",
		"not a url":                               "http://127.0.0.1:19443/v1/sink/anomaly",
	}
	for in, want := range cases {
		t.Setenv("QF_GHOST_SINK_URL", in)
		if got := NewGatekeeper("p.wasm").ghostNodeIP; got != want {
			t.Errorf("override %q -> %q, want %q", in, got, want)
		}
	}
}
