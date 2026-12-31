import { useEffect, useState } from 'react';

const STORAGE_KEY = 'voice_settings';
const DEFAULTS = {
  codec: 'opus',
  echoCancellation: true,
  noiseSuppression: true,
  autoGainControl: true,
};

// Opens the new mic before dropping the old one, so a failure changes nothing.
async function applyMic({ handle, settings, accept, reject }) {
  try {
    const audio = micConstraints(settings);
    const stream = await navigator.mediaDevices.getUserMedia({ audio });
    const [capture] = stream.getAudioTracks();
    handle.replaceTracks({
      tracks: [{ type: 'audio', capture }],
      success: accept,
      error: (reason) => {
        capture.stop();
        reject(reason);
      },
    });
  } catch (error) {
    reject(error);
  }
}

function applyJanus({ configure, settings, key, accept, reject }) {
  configure({ [key]: settings[key] }, accept, reject);
}

// Bitrate of your voice on its way to Janus, not the sampling rate. Janus's own
// bitrate setting covers the way back, so the two don't conflict.
function applyUpload({ handle, settings, accept }) {
  handle.setMaxBitrate('0', settings.upload);
  accept();
}

function applySpeaker({ audio, settings, accept, reject }) {
  audio.setSinkId(settings.speaker).then(accept, reject);
}

// setting -> what applies it when it changes
export const HANDLERS = {
  mic: applyMic,
  echoCancellation: applyMic,
  noiseSuppression: applyMic,
  autoGainControl: applyMic,
  bitrate: applyJanus,
  quality: applyJanus,
  expected_loss: applyJanus,
  upload: applyUpload,
  speaker: applySpeaker,
};

export function loadSettings() {
  try {
    const saved = localStorage.getItem(STORAGE_KEY) ?? '{}';
    return { ...DEFAULTS, ...JSON.parse(saved) };
  } catch {
    return DEFAULTS;
  }
}

export function saveSettings(settings) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(settings));
}

// The browser needs all of these together: any left out go back to its default.
export function micConstraints(settings) {
  return {
    deviceId: settings.mic,
    echoCancellation: settings.echoCancellation,
    // TODO: determine if janus is better for suppression. using browser for now
    // to keep wave bar in sync with the suppression
    noiseSuppression: settings.noiseSuppression,
    autoGainControl: settings.autoGainControl,
  };
}

function Check({ label, value, onChange }) {
  return (
    <label>
      {label}
      <input
        type="checkbox"
        checked={value ?? false}
        onChange={(event) => onChange(event.target.checked)}
      />
    </label>
  );
}

function Select({ label, value, options, onChange }) {
  return (
    <label>
      {label}
      <select
        value={value ?? ''}
        onChange={(event) => onChange(event.target.value)}
      >
        {options.map(([id, text]) => (
          <option key={id} value={id}>{text}</option>
        ))}
      </select>
    </label>
  );
}

// Applies on release, so a drag doesn't send a request for every step.
function Range({ label, value, min, max, step = 1, format, onChange }) {
  const [current, setCurrent] = useState(value);
  const release = () => onChange(current);

  // Slides back if the change was rejected.
  useEffect(() => setCurrent(value), [value]);

  return (
    <label>
      {label}
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={current}
        onChange={(event) => setCurrent(Number(event.target.value))}
        onPointerUp={release}
        onKeyUp={release}
      />
      <span className="value">{format(current)}</span>
    </label>
  );
}

function Name({ value, onChange }) {
  const [current, setCurrent] = useState(value ?? '');

  const save = () => {
    const next = current.trim();
    if (next && next !== value) {
      onChange(next, setCurrent);
    }
  };

  return (
    <label>
      Name
      <input
        value={current}
        maxLength={32}
        onChange={(event) => setCurrent(event.target.value)}
        onBlur={save}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.currentTarget.blur();
          }
        }}
      />
    </label>
  );
}

// A missing number turns the math into NaN, which shows as a dash.
function Stat({ label, value, unit }) {
  const text = Number.isFinite(value) ? `${Math.round(value)} ${unit}` : '–';

  return (
    <div className="stat">
      <span>{label}</span>
      <span>{text}</span>
    </div>
  );
}

function Stats({ handleRef }) {
  const [stats, setStats] = useState({});

  useEffect(() => {
    let last = null;

    const update = async () => {
      // webrtcStuff is janus.js's own name for its connection state
      const pc = handleRef.current?.webrtcStuff?.pc;
      if (!pc) {
        return;
      }

      const reports = {};
      (await pc.getStats()).forEach((report) => {
        reports[report.type] = report;
      });

      const inbound = reports['inbound-rtp'];
      const lost = inbound?.packetsLost;
      const bytes = inbound?.bytesReceived - last?.bytesReceived;
      const elapsed = inbound?.timestamp - last?.timestamp;
      last = inbound;

      setStats({
        connection: pc.connectionState,
        ping: reports['remote-inbound-rtp']?.roundTripTime * 1000,
        jitter: inbound?.jitter * 1000,
        loss: (100 * lost) / (lost + inbound?.packetsReceived),
        receiving: (8 * bytes) / elapsed,
      });
    };

    const timer = setInterval(update, 1000);
    return () => clearInterval(timer);
  }, [handleRef]);

  return (
    <>
      <div className="stat">
        <span>Connection</span>
        <span>{stats.connection ?? '–'}</span>
      </div>
      <Stat label="Ping" value={stats.ping} unit="ms" />
      <Stat label="Jitter" value={stats.jitter} unit="ms" />
      <Stat label="Loss" value={stats.loss} unit="%" />
      <Stat label="Receiving" value={stats.receiving} unit="kbps" />
    </>
  );
}

export function WebrtcSettings({
  handleRef,
  settings,
  name,
  onChange,
  onRename,
}) {
  const [devices, setDevices] = useState([]);
  const canPickSpeaker = 'setSinkId' in HTMLMediaElement.prototype;
  const kbps = (bps) => (bps ? `${bps / 1000} kbps` : 'auto');
  const percent = (value) => `${value}%`;

  useEffect(() => {
    navigator.mediaDevices.enumerateDevices().then(setDevices);
  }, []);

  const options = (kind) => [
    ['', 'Default'],
    ...devices
      .filter((device) => device.kind === kind)
      .filter((device) => device.deviceId && device.deviceId !== 'default')
      .map((device) => [device.deviceId, device.label || 'Unnamed']),
  ];

  // Device names only appear once the mic is allowed, so refresh them on hover.
  return (
    <div
      className="sections"
      onPointerEnter={() => {
        navigator.mediaDevices.enumerateDevices().then(setDevices);
      }}
    >
      <div className="section">
        <b>Input</b>
        <Select
          label="Microphone"
          value={settings.mic}
          options={options('audioinput')}
          onChange={(value) => onChange('mic', value)}
        />
        <Check
          label="Echo cancellation"
          value={settings.echoCancellation}
          onChange={(value) => onChange('echoCancellation', value)}
        />
        <Check
          label="Noise suppression"
          value={settings.noiseSuppression}
          onChange={(value) => onChange('noiseSuppression', value)}
        />
        <Check
          label="Auto gain"
          value={settings.autoGainControl}
          onChange={(value) => onChange('autoGainControl', value)}
        />
        <Range
          label="Send bitrate"
          value={settings.upload ?? 32000}
          min={8000}
          max={128000}
          step={8000}
          format={kbps}
          onChange={(value) => onChange('upload', value)}
        />
      </div>

      <div className="section">
        <b>Output</b>
        {canPickSpeaker && (
          <Select
            label="Speaker"
            value={settings.speaker}
            options={options('audiooutput')}
            onChange={(value) => onChange('speaker', value)}
          />
        )}
        <Range
          label="Receive bitrate"
          value={settings.bitrate ?? 0}
          min={0}
          max={128000}
          step={8000}
          format={kbps}
          onChange={(value) => onChange('bitrate', value)}
        />
        <Range
          label="Quality"
          value={settings.quality ?? 4}
          min={1}
          max={10}
          format={String}
          onChange={(value) => onChange('quality', value)}
        />
        <Range
          label="Expected loss"
          value={settings.expected_loss ?? 0}
          min={0}
          max={20}
          format={percent}
          onChange={(value) => onChange('expected_loss', value)}
        />
        <Select
          label="Codec"
          value={settings.codec}
          options={[['opus', 'Opus'], ['pcmu', 'PCMU'], ['pcma', 'PCMA']]}
          onChange={(value) => onChange('codec', value)}
        />
      </div>

      <div className="section">
        <b>Net</b>
        <Name value={name} onChange={onRename} />
        <Stats handleRef={handleRef} />
      </div>
    </div>
  );
}
