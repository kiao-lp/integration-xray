// Host-only test driver. The service transport can reach only the loopback TLS witness.
package main

import (
	"bytes"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"

	"kiao/worker/internal/core/credentials"
	"kiao/worker/internal/core/httpbroker"
)

type input struct {
	Repo, Revision, Directory, Witness, CA, Socket string
	Connection                                     httpbroker.Connection
	Grants                                         []httpbroker.Grant
}

type loopback struct {
	service, issuer string
	witness         *url.URL
	transport       *http.Transport
}

func (l loopback) RoundTrip(r *http.Request) (*http.Response, error) {
	if r.URL.Scheme != "https" || r.URL.Host != l.service && r.URL.Host != l.issuer {
		return nil, fmt.Errorf("unexpected witness origin")
	}
	req := r.Clone(r.Context())
	req.Host = req.URL.Host
	req.URL.Host = l.witness.Host
	return l.transport.RoundTrip(req)
}

func run() error {
	var cfg input
	reader := json.NewDecoder(os.Stdin)
	if err := reader.Decode(&cfg); err != nil {
		return err
	}
	witness, err := url.Parse(cfg.Witness)
	if err != nil || witness.Scheme != "https" || witness.Hostname() != "127.0.0.1" {
		return fmt.Errorf("expected loopback TLS witness")
	}
	service, err := url.Parse(cfg.Connection.BaseURL)
	if err != nil {
		return err
	}
	issuer, err := url.Parse(cfg.Connection.TokenURL)
	if err != nil {
		return err
	}
	roots := x509.NewCertPool()
	cert, err := os.ReadFile(cfg.CA)
	if err != nil || !roots.AppendCertsFromPEM(cert) {
		return fmt.Errorf("test CA unavailable")
	}
	store, err := credentials.Open(filepath.Join(cfg.Directory, "dcms"), filepath.Join(cfg.Directory, "account"), filepath.Join(cfg.Directory, "legacy"))
	if err != nil {
		return err
	}
	reg, err := httpbroker.OpenRegistry(store.Location())
	if err != nil {
		return err
	}
	receipt, err := reg.Import(cfg.Repo, cfg.Revision)
	if err != nil {
		return err
	}
	if _, err = reg.Approve(receipt.Revision); err != nil {
		return err
	}
	raw, err := json.Marshal(cfg.Connection)
	if err != nil {
		return err
	}
	if err = httpbroker.ConfigureConnection(store, "witness", bytes.NewReader(raw)); err != nil {
		return err
	}
	for i := range cfg.Grants {
		cfg.Grants[i].Connection = "witness"
		cfg.Grants[i].Approval = receipt.Revision
	}
	broker := httpbroker.Broker{Registry: reg, Store: store, Log: slog.New(slog.NewJSONHandler(os.Stderr, nil)), Transport: loopback{service.Host, issuer.Host, witness,
		&http.Transport{TLSClientConfig: &tls.Config{RootCAs: roots, MinVersion: tls.VersionTLS12}}}}
	session, err := broker.Open(cfg.Grants, func() bool { return true })
	if err != nil {
		return err
	}
	listener, err := net.Listen("unix", cfg.Socket)
	if err != nil {
		return err
	}
	if err = os.Chmod(cfg.Socket, 0600); err != nil {
		return err
	}
	server := http.Server{Handler: session}
	go server.Serve(listener)
	if err = json.NewEncoder(os.Stdout).Encode(receipt); err != nil {
		return err
	}
	// Control commands are available to the test owner only through its private pipe.
	for {
		var cmd string
		if err = reader.Decode(&cmd); err == io.EOF {
			break
		} else if err != nil {
			return err
		}
		switch cmd {
		case "revoke":
			err = httpbroker.ConfigureConnection(store, "witness", nil)
		default:
			return fmt.Errorf("unexpected test control")
		}
		if err != nil {
			return err
		}
		if err = json.NewEncoder(os.Stdout).Encode(true); err != nil {
			return err
		}
	}
	return server.Close()
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
