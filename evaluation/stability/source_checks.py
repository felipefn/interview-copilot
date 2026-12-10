"""Exercise a disposable audio bundle, restart, and explicit source disconnection."""
import json
import math
import os
import queue
import plistlib
import re
import signal
import struct
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

capture = Path("swift-capture/.build/debug/swift-capture").resolve()
with tempfile.TemporaryDirectory(prefix="ic-audio-apps-") as directory:
    root = Path(directory)
    executable = root / "AudioFixture"
    subprocess.run(["/usr/bin/swiftc", str(Path(__file__).with_name("AudioFixture.swift")), "-o", str(executable)], check=True)
    env = os.environ.copy()
    processes = []

    def fixture(name, suffix):
        bundle = root / (name + ".app")
        macos = bundle / "Contents" / "MacOS"
        macos.mkdir(parents=True)
        exe = macos / "AudioFixture"
        exe.write_bytes(executable.read_bytes())
        exe.chmod(0o755)
        identifier = "local.interviewcopilot.check." + suffix
        with (bundle / "Contents" / "Info.plist").open("wb") as file:
            plistlib.dump({"CFBundleIdentifier": identifier, "CFBundleName": name,
                           "CFBundleExecutable": exe.name, "CFBundlePackageType": "APPL"}, file)
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(bundle)], check=True)
        return exe, "app:" + identifier

    def sine(name, hz, amplitude):
        path = root / name
        with wave.open(str(path), "wb") as stream:
            stream.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            stream.writeframes(b"".join(struct.pack("<h", int(32760*amplitude*math.sin(math.tau*hz*i/48000)))
                                       for i in range(48000)))
        return path

    def start(exe, sound, volume="0.2"):
        p = subprocess.Popen([str(exe), str(sound), volume], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        processes.append(p)
        return p

    def sources():
        result = subprocess.run([capture, "list-audio-sources", "--json"], capture_output=True, check=True, timeout=5)
        return json.loads(result.stdout)

    def await_sources(*ids):
        until=time.monotonic()+12
        while time.monotonic()<until:
            found={s["id"]:s for s in sources()}
            if all(key in found for key in ids):
                return found
            time.sleep(.25)
        raise RuntimeError(f"Missing sources {ids}; observed {list(found)}")

    def monitor(identifier):
        p = subprocess.Popen([capture, "capture-system", "--audio-source", identifier],
                             stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        processes.append(p)
        return p

    def rms(output):
        return [float(v) for v in re.findall(r"rms=(\d+\.\d+)", output)]

    def end(p, *, interrupt=True, timeout=10):
        if interrupt and p.poll() is None: p.send_signal(signal.SIGINT)
        out, err = p.communicate(timeout=timeout)
        assert "Could not release" not in err, err
        return p.returncode, out, err

    low, low_id = fixture("Interview Audio Low", "low")
    high, high_id = fixture("Interview Audio High", "high")
    low_wav = sine("low.wav", 400, .09)
    high_wav = sine("high.wav", 917, .34)
    try:
        p = start(low, low_wav)
        q = start(high, high_wav)
        found = await_sources(low_id, high_id)
        print("DISCOVERY", [key for key in (low_id, high_id) if key in found], flush=True)
        captures = {key: monitor(key) for key in ("system", low_id, high_id)}
        time.sleep(3.2)
        levels = {}
        for key, cap in captures.items():
            code, out, err = end(cap)
            assert code == 0 and rms(out), (key, code, out, err)
            levels[key]=rms(out)
        assert max(levels[low_id]) < min(levels[high_id]) and max(levels["system"]) >= min(levels[high_id]), levels
        assert p.poll() is None and q.poll() is None
        print("ISOLATION RMS", levels, flush=True)

        restartable = monitor(low_id)
        time.sleep(1.3)
        p.terminate()
        p.wait(timeout=5)
        time.sleep(.8)
        p = start(low, low_wav)
        await_sources(low_id)
        time.sleep(2.2)
        code, out, err = end(restartable)
        assert code==0 and sum(v > .005 for v in rms(out))>=2, (code,out,err)
        print("RESTART RMS",rms(out), flush=True)

        disconnect = monitor(low_id)
        time.sleep(1.2)
        p.terminate()
        p.wait(timeout=5)
        code, out, err = end(disconnect, interrupt=False)
        assert code==76 and "disconnected" in err, (code,err)
        print("DISCONNECT", code, err.strip().replace("\n"," / "), flush=True)

        phrase = root / "phrase.aiff"
        subprocess.run(["/usr/bin/say", "-v","Samantha","-o",str(phrase),
                        "Flutter builds user interfaces from reusable widgets."], check=True)
        pcm = root / "phrase.wav"
        subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16", str(phrase), str(pcm)], check=True)
        spoken = root / "phrase-with-pause.wav"
        with wave.open(str(pcm), "rb") as source, wave.open(str(spoken), "wb") as target:
            target.setparams(source.getparams())
            target.writeframes(source.readframes(source.getnframes()))
            target.writeframes(bytes(int(source.getframerate() * 2.5) * source.getsampwidth() * source.getnchannels()))
        p=start(low,spoken,volume="0.8")
        await_sources(low_id)
        speech = subprocess.Popen([capture,"transcribe-system","--language","en-US","--json","--audio-source",low_id],
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        processes.append(speech)
        lines=[]
        final=threading.Event()
        def read():
            for line in speech.stdout:
                event=json.loads(line)
                lines.append(event)
                if event["type"]=="final" and "widgets" in event["text"].lower(): final.set()
        reader=threading.Thread(target=read,daemon=True)
        reader.start()
        recognized=final.wait(18)
        if speech.poll() is None: speech.send_signal(signal.SIGINT)
        code=speech.wait(timeout=10)
        reader.join(timeout=3)
        err=speech.stderr.read()
        assert "Could not release" not in err, err
        assert code==0 and recognized, (code,err,lines[-5:])
        print("TRANSCRIPTION", [e["text"] for e in lines if e["type"]=="final"], flush=True)
        print("SYSTEM/APP CAPTURES EXITED", all(cap.poll() is not None for cap in captures.values()), flush=True)
        backend = subprocess.Popen(
            [".venv/bin/interview-copilot", "live", "--json", "--profile", "mobile", "--no-rag", "--audio-source", low_id],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=os.environ | {"IC_LMSTUDIO_MODEL": "qwen3.5-9b-mlx", "IC_DISABLE_THINKING": "0"},
        )
        processes.append(backend)
        incoming=queue.Queue()
        def backend_output():
            for line in backend.stdout:
                incoming.put(json.loads(line))
            incoming.put(None)
        threading.Thread(target=backend_output, daemon=True).start()
        def receive(kind):
            until=time.monotonic()+22
            while time.monotonic()<until:
                current=incoming.get(timeout=max(.1,until-time.monotonic()))
                assert current is not None and current["type"]!="error", current
                if current["type"]==kind: return current
            raise RuntimeError(f"No {kind}")
        def send(kind):
            backend.stdin.write(json.dumps({"version":1,"type":kind,"request_id":kind})+"\n")
            backend.stdin.flush()
        receive("session.ready")
        send("session.start")
        assert receive("session.started")["payload"]["audio_source"]["id"]==low_id
        text=receive("transcription.final")["payload"]["text"]
        assert "widgets" in text.lower(), text
        send("session.stop")
        assert receive("session.stopped")["payload"]["reason"]=="requested"
        assert backend.wait(timeout=8)==0
        assert "Could not release" not in backend.stderr.read()
        print("LIVE SELECTED SOURCE", low_id, text, flush=True)

    finally:
        for proc in reversed(processes):
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=3)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=3)
