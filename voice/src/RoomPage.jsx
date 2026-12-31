import { useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router';
import adapter from 'webrtc-adapter';
import { InputVisualizer } from './input_visualizer';
import {
  HANDLERS,
  WebrtcSettings,
  loadSettings,
  micConstraints,
  saveSettings,
} from './webrtc_settings';

const { Janus } = window;
// Same addresses as the demo's settings.js.
const { protocol, hostname } = window.location;
const PORT = protocol === 'https:' ? 8089 : 8088;
const SERVER = `${protocol}//${hostname}:${PORT}/janus`;
const JOINING = 'Joining…';

Janus.init({
  debug: ['warn', 'error'],
  dependencies: Janus.useDefaultDependencies({ adapter }),
});

function getUser() {
  const user = document.cookie.match(/(?:^|; )user=([^;]*)/)?.[1];
  try {
    return user ? decodeURIComponent(user) : null;
  } catch {
    // Unreadable, so start without a name.
    return null;
  }
}

function VolumeSlider({ icon, label, disabled, onChange, onRelease }) {
  const [value, setValue] = useState(100);
  const release = () => onRelease?.(value, setValue);

  const handleChange = (event) => {
    const next = Number(event.target.value);
    setValue(next);
    onChange?.(next);
  };

  return (
    <div className="volume">
      <span>{icon}</span>
      <input
        type="range"
        min="0"
        max="100"
        aria-label={label}
        value={value}
        disabled={disabled}
        onChange={handleChange}
        onPointerUp={release}
        onKeyUp={release}
      />
      <span className="percent">{value}%</span>
    </div>
  );
}

function UserCircle({ name, muted }) {
  return (
    <div className={muted ? 'circle muted' : 'circle'}>
      {muted && <span>🔇</span>}
      <span className="name">{name ?? 'null'}</span>
    </div>
  );
}

function Room({ roomId, name, onRename }) {
  const audioRef = useRef(null);
  const handleRef = useRef(null);
  const volumeRef = useRef(100);
  // Requests Janus hasn't answered yet. It answers in order.
  const repliesRef = useRef([]);
  const [notice, setNotice] = useState(null);
  const [settings, setSettings] = useState(loadSettings);
  const [users, setUsers] = useState({});
  const [muted, setMuted] = useState(false);
  const [status, setStatus] = useState(JOINING);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let closed = false;
    let session = null;
    let handle = null;

    // Turns the mic off and leaves the room.
    const disconnect = () => {
      closed = true;
      session?.destroy({ cleanupHandles: true });
      repliesRef.current = [];
      setUsers({});
    };

    const fail = (reason) => {
      if (closed) {
        return;
      }

      disconnect();
      setStatus(reason?.message ?? String(reason));
    };

    const onmessage = (msg, jsep) => {
      if (closed) {
        return;
      }

      if (msg.error) {
        // With nothing waiting for an answer, it was the join that failed.
        const reject = repliesRef.current.shift()?.reject ?? fail;
        reject(msg.error);
        return;
      }

      if (msg.result) {
        repliesRef.current.shift()?.accept();
      }

      if (msg.audiobridge === 'destroyed') {
        fail('This room was closed.');
        return;
      }

      // Our own join has an id; other people's joins don't.
      if (msg.audiobridge === 'joined' && msg.id) {
        handleRef.current = handle;
        setStatus(null);
        const capture = micConstraints(settings);
        handle.createOffer({
          tracks: [{ type: 'audio', capture, recv: true }],
          success: (offer) => {
            if (!closed) {
              configure({}, () => {}, fail, offer);
            }
          },
          error: fail,
        });
      }

      // Sent when people join, mute or unmute.
      if (msg.participants) {
        const entries = msg.participants.map((user) => [user.id, user]);
        setUsers((current) => ({ ...current, ...Object.fromEntries(entries) }));
      }

      const left = msg.leaving ?? msg.kicked;
      if (left) {
        setUsers(({ [left]: _, ...rest }) => rest);
      }

      if (jsep) {
        handle.handleRemoteJsep({ jsep, error: fail });
      }
    };

    session = new Janus({
      server: SERVER,
      iceServers: [],
      error: fail,
      success: () => {
        if (closed) {
          session.destroy();
          return;
        }

        session.attach({
          plugin: 'janus.plugin.audiobridge',
          error: fail,
          onmessage,
          onremotetrack: (track, mid, on) => {
            if (on && !closed) {
              const audio = audioRef.current;
              audio.srcObject = new MediaStream([track]);
              audio.play().catch((error) => {
                if (error.name === 'NotAllowedError') {
                  notify('Click anywhere to hear the room.');
                  const play = () => audio.play().catch(notify);
                  document.addEventListener('click', play, { once: true });
                }
              });
            }
          },
          onlocaltrack: (track, on) => {
            if (on || closed) {
              return;
            }

            // Switching mics gets here too, but takes the old one out first.
            const [sender] = handle.webrtcStuff.pc.getSenders();
            if (sender.track === track) {
              notify('Your mic was disconnected. Pick another one.');
            }
          },
          webrtcState: (on) => {
            if (!on) {
              fail('The call was disconnected.');
              return;
            }

            if (settings.upload) {
              handle.setMaxBitrate('0', settings.upload);
            }
          },
          connectionState: (state) => {
            if (state === 'failed') {
              fail('Lost the audio connection.');
            }
          },
          success: (attached) => {
            handle = attached;
            // Carries mute and volume over, because changing codec rejoins.
            handle.send({
              message: {
                request: 'join',
                room: roomId,
                // Left out until it's set: Janus only takes text here.
                display: name ?? undefined,
                muted,
                volume: volumeRef.current,
                codec: settings.codec,
                // The browser does this one. See micConstraints.
                denoise: false,
                bitrate: settings.bitrate,
                quality: settings.quality,
                expected_loss: settings.expected_loss,
              },
            });
          },
        });
      },
    });

    return () => {
      disconnect();
      setStatus(JOINING);
    };
    // Everything else is applied live, without rejoining.
  }, [roomId, settings.codec, attempt]);

  // The saved speaker. Later changes go through its handler.
  useEffect(() => {
    if (settings.speaker) {
      audioRef.current.setSinkId?.(settings.speaker).catch(notify);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => setNotice(null), 5000);
    return () => clearTimeout(timer);
  }, [notice]);

  const notify = (reason) => {
    setNotice(reason?.message ?? String(reason));
  };

  // Calls accept or reject once Janus answers.
  const configure = (changes, accept, reject = notify, jsep) => {
    const reply = { accept, reject };
    repliesRef.current.push(reply);
    handleRef.current.send({
      message: { request: 'configure', ...changes },
      jsep,
      error: (reason) => {
        // It never reached Janus, so there won't be an answer.
        repliesRef.current = repliesRef.current.filter((r) => r !== reply);
        reject(reason);
      },
    });
  };

  // Cuts the mic here first, so muting never waits for Janus. If Janus says no,
  // stay muted.
  const toggleMute = () => {
    const handle = handleRef.current;
    const next = !muted;
    const reject = (reason) => {
      handle.muteAudio();
      setMuted(true);
      notify(reason);
    };

    if (next) {
      handle.muteAudio();
    } else {
      handle.unmuteAudio();
    }

    setMuted(next);
    configure({ muted: next }, () => {}, reject);
  };

  // `reset` puts the control back to the value it's given.
  const setMicVolume = (volume, reset) => {
    const accept = () => {
      volumeRef.current = volume;
    };
    const reject = (reason) => {
      reset(volumeRef.current);
      notify(reason);
    };
    configure({ volume }, accept, reject);
  };

  const changeSetting = (key, value) => {
    const next = { ...settings, [key]: value };
    const accept = () => saveSettings({ ...loadSettings(), [key]: value });
    const reject = (reason) => {
      setSettings((current) => ({ ...current, [key]: settings[key] }));
      notify(reason);
    };
    setSettings(next);

    // Codec has no handler: changing it rejoins the room.
    if (!HANDLERS[key]) {
      accept();
      return;
    }

    HANDLERS[key]({
      handle: handleRef.current,
      audio: audioRef.current,
      settings: next,
      key,
      configure,
      accept,
      reject,
    });
  };

  const rename = (next, reset) => {
    const reject = (reason) => {
      reset(name ?? '');
      notify(reason);
    };
    configure({ display: next }, () => onRename(next), reject);
  };

  const setMasterVolume = (volume) => {
    audioRef.current.volume = volume / 100;
  };

  return (
    <div
      className="room"
      style={{ backgroundImage: `url("/backgrounds/${roomId}.jpg")` }}
    >
      <div className="users">
        {Object.values(users).map((user) => (
          <UserCircle key={user.id} name={user.display} muted={user.muted} />
        ))}
      </div>
      {!status && (
        <div className="panels">
          <div className="settings">
            <WebrtcSettings
              handleRef={handleRef}
              settings={settings}
              name={name}
              onChange={changeSetting}
              onRename={rename}
            />
          </div>
          <InputVisualizer
            handleRef={handleRef}
            volumeRef={volumeRef}
            muted={muted}
          />
        </div>
      )}
      {(status || notice) && (
        <div className="notice" role="status">
          {status || notice}
          {status && status !== JOINING && (
            <button onClick={() => setAttempt(attempt + 1)}>Rejoin</button>
          )}
        </div>
      )}
      <div className="controls">
        <UserCircle name={name} muted={muted} />
        <button disabled={status} onClick={toggleMute}>
          {muted ? 'Unmute' : 'Mute'}
        </button>
        <div className="volumes">
          <VolumeSlider
            icon="🎤"
            label="Mic volume"
            disabled={status}
            onRelease={setMicVolume}
          />
          <VolumeSlider
            icon="🔊"
            label="Master volume"
            onChange={setMasterVolume}
          />
        </div>
      </div>
      <audio ref={audioRef} autoPlay />
    </div>
  );
}

export function RoomRoute() {
  //const roomId = Number(useParams().roomId);
  const roomId = 1234;
  const [user, setUser] = useState(getUser);

  const save = (name) => {
    const value = encodeURIComponent(name);
    document.cookie = `user=${value}; max-age=31536000; path=/; samesite=lax`;
    setUser(name);
  };

  return <Room key={roomId} roomId={roomId} name={user} onRename={save} />;
}
