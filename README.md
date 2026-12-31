# vidctl

An always-on screen recorder for Hyprland, with awesome (X11) as backup. It can also run live streams.
The recorder backend can be swapped and is currently [gpu-screen-recorder](https://git.dec05eba.com/gpu-screen-recorder/about/).

```
vidctl on | off                 hard start/stop of the replay buffer (RAM, nothing hits disk)
vidctl clip [secs]              save the last N seconds (default 120)
vidctl rec                      toggle continuous recording (+ webcam, same filename stem)
vidctl stream [target]          toggle a live stream (default: mediamtx)
vidctl status
```
These all combine. While the buffer is on, you can clip, record and stream at the same time.

Output goes to `<video_root>/<rule>/<stamp>_<title>[_clip|_cam].mkv`. Each file has a `.ts` first-frame timestamp sidecar alongside it, for syncing screen and camera in the editor.
`video_root` must already exist; vidctl refuses to run if it doesn't, which catches an unmounted drive.

## Install
```bash
ln -s "$PWD/vidctl" ~/.local/bin/vidctl           # from the repo root
install -Dm644 vidrec.conf.example ~/.config/vidrec/vidrec.conf
install -Dm644 rules -t ~/.config/vidrec/
install -Dm644 streams/mediamtx.conf.example ~/.config/vidrec/streams/mediamtx.conf
$EDITOR ~/.config/vidrec/vidrec.conf          # set video_root, check [monitor]
```
Other stream targets: copy `streams/<name>.conf.example` to `~/.config/vidrec/streams/<name>.conf` and fill in the empty values.

Hotkeys for awesome, in `globalkeys` in rc.lua:
```lua
awful.key({ modkey }, "p", function() awful.spawn("vidctl clip") end),
awful.key({ modkey, "Shift" }, "p", function() awful.spawn("vidctl rec") end),
awful.key({ modkey, "Mod1" }, "p", function() awful.spawn("vidctl stream") end),
-- autostart: awful.spawn.once("vidctl on")
```

## Configuration
Per-machine values live in gitignored `.env` files; copy the `.env.example` next to each:
- `scripts/.env`: the MediaMTX `.m3u` hook (install it next to the hook; exported variables win).
- `audio/.env`: `NETAUDIO_PEERS` and `NETAUDIO_BASE_PORT`, exported by your deploy script.

vidctl's stream secrets (e.g. `TWITCH_KEY`) come from your session environment.

## Gentoo

### Required (recording host)
| Package | USE / setting | Why |
|---|---|---|
| `dev-lang/python` | ≥ 3.11 | vidctl (stdlib only) |
| `media-video/gpu-screen-recorder` | GURU overlay, `~amd64`, USE `filecaps` (default on) | capture + encode backend (tested with 6.1.7) |
| `media-video/ffmpeg` | `vaapi` | GPU (VCN) encoding used by gsr |
| `media-libs/mesa` | `vaapi`; make.conf `VIDEO_CARDS="amdgpu radeonsi"` | VA-API driver for the RX 6950 XT |
| `media-video/mkvtoolnix` | `-gui` is enough | `mkvpropedit`: writes title metadata in place, instantly |

```bash
sudo eselect repository enable guru && sudo emaint sync -r guru
echo 'media-video/gpu-screen-recorder ~amd64' | sudo tee -a /etc/portage/package.accept_keywords
# package.use is a single file here, so always append (-a):
echo 'media-video/ffmpeg vaapi'   | sudo tee -a /etc/portage/package.use
echo 'media-libs/mesa vaapi'      | sudo tee -a /etc/portage/package.use
echo 'media-video/mkvtoolnix -gui' | sudo tee -a /etc/portage/package.use
sudo emerge -av media-video/gpu-screen-recorder media-video/mkvtoolnix
```
#### Capture permission (`gsr-kms-server`)
**Invariant:** `getcap /usr/bin/gsr-kms-server` must print `cap_sys_admin=ep`. vidctl assumes it and doesn't check it.

Capturing a monitor by name (`-w DP-1`) goes through gsr's small KMS helper, `gsr-kms-server`, which needs `cap_sys_admin`. Without it, gsr asks for root through polkit every time it starts. From a hotkey or `exec-once` there's no terminal to answer that prompt, so the capture fails.

```bash
sudo setcap cap_sys_admin+ep /usr/bin/gsr-kms-server
getcap /usr/bin/gsr-kms-server        # expect: /usr/bin/gsr-kms-server cap_sys_admin=ep
```
Re-run the `setcap` line after any gsr upgrade or re-emerge if the password prompt comes back.

This is upstream's intended setup. In the 6.1.7 source:
- **The USE flag:** the ebuild turns `filecaps` into `-Dcapabilities=true` (`$(meson_use filecaps capabilities)`).
- **The option:** `meson_options.txt` defines `capabilities` (default `true`) as "Set binary admin capability on gsr-kms-server binary to remove password prompt…".
- **The install step:** `meson.build` then runs `extra/meson_post_install.sh`, which does `/usr/sbin/setcap cap_sys_admin+ep …/bin/gsr-kms-server`.
- **The docs:** the README FAQ "Password prompt shows up when I try to record my screen" describes the same thing.

On this box, gsr 6.1.7 with `+filecaps` still ended up with no capability on `/usr/bin/gsr-kms-server`. The script only prints `!!! Please re-run install as root` on failure, so the emerge looked clean. Running `setcap` by hand applies what the flag was meant to apply.

Trade-off: with the capability set, **any local user** can capture screens through `gsr-kms-server`, which matters on a machine with a second account. There are two alternatives:
- **A polkit rule** allowing only your user to run `/usr/bin/gsr-kms-server` (build with `-filecaps`).
- **`-w portal`**, which needs no root at all but requires `xdg-desktop-portal-hyprland` with the 2026-08-29 fix.

Check that VA-API works with `vainfo | grep -iE 'HEVC.*EncSlice|H264.*EncSlice'` (from `media-video/libva-utils`). Encoding needs both rows.

### Optional (recording host)
| Package | USE | Needed for |
|---|---|---|
| `media-video/ffmpeg` | `x264` | `encoder = cpu` (e.g. `streams/twitch.conf`) |
| `x11-misc/xdotool`, `x11-apps/xprop` | | window title/class on X11 (awesome) |
| `x11-libs/libnotify` | | `notify = yes` (`notify-send`; needs a notification daemon, e.g. mako/dunst) |
| `media-video/pipewire` | `sound-server` | audio tracks (`default_output`/`default_input`) |

Hyprland provides `hyprctl`, which is used for the focused window. No extra package is needed.

### Stream viewer (`streams/ssh.conf`)
| Package | Why |
|---|---|
| `media-video/mpv` | plays the UDP stream (`--hwdec=auto` decodes H.264 in hardware) |
| `net-misc/openssh` | `vidctl stream ssh` starts mpv on the viewer over ssh |

Set up key auth once with `ssh-copy-id <user>@<viewer-ip>`. A password prompt would block the stream from starting.

### Webcam
The webcam needs no extra package; the kernel's V4L2 driver is enough. Point `[camera] device` at the stable path `/dev/v4l/by-id/...-video-index0`, never `/dev/video0`.
