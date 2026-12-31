package main

import (
	"log"
	"net"
	"net/http"
	"os"
	"strings"
)

const SrvDir string = "/srv/voice"
const WebDir string = SrvDir + "/www"
const TlsDir string = SrvDir

const TlsKey string = "voice.key"
const TlsCert string = "voice.crt"

const TlsKeyPath = TlsDir + "/" + TlsKey
const TlsCertPath = TlsDir + "/" + TlsCert

func main() {
	port := os.Getenv("VOICE_PORT")
	// guarantees at least [""]
	addrs := strings.Split(os.Getenv("VOICE_ADDRS"), ",")

	if port == "" || (len(addrs) == 1 && addrs[0] == "") {
		log.Fatal("VOICE_PORT or VOICE_ADDRS not set or empty")
	}

	handler := http.FileServer(http.Dir(WebDir))
	errs := make(chan error)

	for _, addr := range addrs {
		a := net.JoinHostPort(addr, port)
		ln, err := net.Listen("tcp4", a)
		if err != nil {
			log.Fatal(err)
		}
		go func(a string, ln net.Listener) {
			log.Println("listening on https://" + a)
			errs <- http.ServeTLS(ln, handler, TlsCertPath, TlsKeyPath)
		}(a, ln)
	}

	log.Fatal(<-errs)
}
