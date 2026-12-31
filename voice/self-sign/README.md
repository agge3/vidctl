self-sign a CA for local https, so that browsers do not have to *dangerously*
allow webrtc over unencrypted http.

# Dependencies
mkcert

```bash
# gentoo
sudo emerge -av app-misc/mkcert
```

# Setup
```bash
# install the CA into webbrowser trust store
mkcert -install 

# ips that host the website in the network
MY_IPS=("a" "b")

# create "voice" cert for ips
mkcert -ecdsa -cert-file voice.crt -key-file voice.key "${MY_IPS[@]}" voice
```

# Sharing (Other Users Can Connect)
```bash
./share.sh <SSH_TARGET>
```
