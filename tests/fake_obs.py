#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fake_obs.py — a stand-in for OBS + obs-websocket 5.x, for testing OBS Record
on a machine without OBS or the Elgato.

It implements only the requests OBS Record sends, keeps a little state
(profiles, scene, inputs, recording) and writes dummy recording files so the
MKV -> MP4 remux wait can be exercised. It is NOT a faithful OBS: whatever
passes here still has to be confirmed on the real Mac (see README "未確認").
"""

import asyncio
import base64
import io
import json
import os
import random
import threading
import time
from pathlib import Path

import websockets

PROFILES = []
for q in ("OBSRecord_4K_High", "OBSRecord_4K_Std", "OBSRecord_1080p"):
    for fps in ("", "_60"):
        for fmt in ("", "_mp4"):
            PROFILES.append(q + fps + fmt)


class FakeOBS:
    def __init__(self, port=4455):
        self.port = port
        self.requests = []            # (type, data) log for assertions
        self.fail = {}                # requestType -> comment  (make a request fail)
        self.picture = "black"        # black / static / moving
        self.audio_mul = 0.0          # Elgato audio peak (0..1)
        self.devices_present = True
        self.reset_state()
        self._loop = None
        self._server = None
        self._clients = set()
        self._thread = None

    def reset_state(self):
        self.profile = "Untitled"
        self.profiles = ["Untitled"] + PROFILES
        self.collection = "Untitled"
        self.collections = ["Untitled"]
        self.scenes = ["シーン"]
        self.inputs = {}
        self.params = {("Output", "FilenameFormatting"): "%CCYY-%MM-%DD %hh-%mm-%ss",
                       ("AdvOut", "RecFilePath"): "/tmp"}
        self.recording = False
        self.rec_started = 0.0
        self.rec_path = None

    # ------------------------------------------------------------ server plumbing
    def start(self):
        ready = threading.Event()

        def run():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)

            async def main():
                self._server = await websockets.serve(self._handle, "localhost", self.port)
                ready.set()
                asyncio.ensure_future(self._meter_loop())
                await self._server.wait_closed()

            try:
                self._loop.run_until_complete(main())
            except Exception:
                pass

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        ready.wait(10)

    def stop(self):
        """Simulates OBS going away (closes every connection)."""
        if self._loop and self._server:
            async def shut():
                self._server.close()
                for ws in list(self._clients):
                    await ws.close()
            fut = asyncio.run_coroutine_threadsafe(shut(), self._loop)
            try:
                fut.result(5)
            except Exception:
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread = None

    async def _handle(self, ws):
        await ws.send(json.dumps({"op": 0, "d": {"obsWebSocketVersion": "5.5.0",
                                                 "rpcVersion": 1}}))
        subs = 0
        try:
            async for raw in ws:
                msg = json.loads(raw)
                op, d = msg["op"], msg["d"]
                if op == 1:
                    subs = d.get("eventSubscriptions", 0)
                    ws.subs = subs
                    self._clients.add(ws)
                    await ws.send(json.dumps({"op": 2, "d": {"negotiatedRpcVersion": 1}}))
                elif op == 6:
                    rtype, rid = d["requestType"], d["requestId"]
                    data = d.get("requestData") or {}
                    self.requests.append((rtype, data))
                    try:
                        if rtype in self.fail:
                            raise RuntimeError(self.fail[rtype])
                        res = self._request(rtype, data)
                        status = {"result": True, "code": 100}
                    except Exception as e:
                        res, status = None, {"result": False, "code": 600, "comment": str(e)}
                    out = {"requestType": rtype, "requestId": rid, "requestStatus": status}
                    if res is not None:
                        out["responseData"] = res
                    await ws.send(json.dumps({"op": 7, "d": out}))
                    for ev in self._pending_events():
                        await self._broadcast(*ev)
        except websockets.ConnectionClosed:
            pass
        finally:
            self._clients.discard(ws)

    async def _broadcast(self, etype, edata, intent):
        for ws in list(self._clients):
            if getattr(ws, "subs", 0) & intent:
                try:
                    await ws.send(json.dumps({"op": 5, "d": {
                        "eventType": etype, "eventIntent": intent, "eventData": edata}}))
                except Exception:
                    pass

    async def _meter_loop(self):
        while True:
            await asyncio.sleep(0.1)
            if VIDEO_IN in self.inputs or AUDIO_IN in self.inputs:
                m = self.audio_mul * (0.8 + 0.2 * random.random())
                await self._broadcast("InputVolumeMeters", {"inputs": [
                    {"inputName": AUDIO_IN, "inputLevelsMul": [[m, m, m], [m, m, m]]}]},
                    1 << 16)
            # delayed remux
            for path, due in list(self._remux_due.items()):
                if time.time() >= due:
                    Path(path).with_suffix(".mp4").write_bytes(b"\0" * 2048)
                    del self._remux_due[path]

    _remux_due = {}
    _events = []

    def _pending_events(self):
        ev, self._events = self._events, []
        return ev

    # ------------------------------------------------------------ requests
    def _request(self, t, d):
        if t == "GetVersion":
            return {"obsVersion": "31.1.2", "obsWebSocketVersion": "5.5.0", "rpcVersion": 1,
                    "availableRequests": [], "supportedImageFormats": ["jpg", "png"],
                    "platform": "macos", "platformDescription": "fake"}
        if t == "GetRecordStatus":
            dur = int((time.time() - self.rec_started) * 1000) if self.recording else 0
            return {"outputActive": self.recording, "outputPaused": False,
                    "outputTimecode": "00:00:00.000", "outputDuration": dur,
                    "outputBytes": dur * 3000}
        if t == "StartRecord":
            if self.recording:
                raise RuntimeError("Output is already active")
            folder = self.params[("AdvOut", "RecFilePath")]
            fmt = self.params[("Output", "FilenameFormatting")]
            name = (fmt.replace("%CCYY", time.strftime("%Y")).replace("%MM", time.strftime("%m"))
                    .replace("%DD", time.strftime("%d")).replace("%hh", time.strftime("%H"))
                    .replace("%mm", time.strftime("%M")).replace("%ss", time.strftime("%S")))
            ext = "mp4" if self.profile.endswith("_mp4") else "mkv"
            self.rec_path = str(Path(folder) / f"{name}.{ext}")
            self.recording, self.rec_started = True, time.time()
            Path(self.rec_path).write_bytes(b"\0" * 1024)
            self._events.append(("RecordStateChanged", {"outputActive": True,
                                 "outputState": "OBS_WEBSOCKET_OUTPUT_STARTED",
                                 "outputPath": None}, 64))
            return None
        if t == "StopRecord":
            if not self.recording:
                raise RuntimeError("Output is not active")
            self.recording = False
            if self.rec_path.endswith(".mkv"):
                self._remux_due[self.rec_path] = time.time() + 2.0
            self._events.append(("RecordStateChanged", {"outputActive": False,
                                 "outputState": "OBS_WEBSOCKET_OUTPUT_STOPPED",
                                 "outputPath": self.rec_path}, 64))
            return {"outputPath": self.rec_path}
        if t == "GetProfileList":
            return {"currentProfileName": self.profile, "profiles": self.profiles}
        if t == "SetCurrentProfile":
            if d["profileName"] not in self.profiles:
                raise RuntimeError("No profile was found by that name")
            self.profile = d["profileName"]
            return None
        if t == "SetRecordDirectory":
            self.params[("AdvOut", "RecFilePath")] = d["recordDirectory"]
            return None
        if t == "SetProfileParameter":
            self.params[(d["parameterCategory"], d["parameterName"])] = d["parameterValue"]
            return None
        if t == "GetProfileParameter":
            v = self.params.get((d["parameterCategory"], d["parameterName"]))
            return {"parameterValue": v, "defaultParameterValue": None}
        if t == "GetSceneCollectionList":
            return {"currentSceneCollectionName": self.collection,
                    "sceneCollections": self.collections}
        if t == "SetCurrentSceneCollection":
            self.collection = d["sceneCollectionName"]
            return None
        if t == "CreateSceneCollection":
            self.collections.append(d["sceneCollectionName"])
            self.collection = d["sceneCollectionName"]
            self.scenes, self.inputs = ["シーン"], {}
            return None
        if t == "GetSceneList":
            return {"currentProgramSceneName": self.scenes[0], "currentPreviewSceneName": None,
                    "scenes": [{"sceneName": s, "sceneIndex": i} for i, s in enumerate(self.scenes)]}
        if t == "CreateScene":
            self.scenes.append(d["sceneName"])
            return {"sceneUuid": "x"}
        if t == "SetCurrentProgramScene":
            return None
        if t == "GetInputKindList":
            return {"inputKinds": ["av_capture_input_v2", "coreaudio_input_capture",
                                   "coreaudio_output_capture", "screen_capture"]}
        if t == "GetInputList":
            return {"inputs": [{"inputName": n, "inputKind": k, "unversionedInputKind": k}
                               for n, k in self.inputs.items()]}
        if t == "CreateInput":
            self.inputs[d["inputName"]] = d["inputKind"]
            return {"inputUuid": "x", "sceneItemId": len(self.inputs)}
        if t == "GetInputPropertiesListPropertyItems":
            p = d["propertyName"]
            if p == "device":
                items = [{"itemName": "MacBook の iPhone のカメラ", "itemValue": "iphone", "itemEnabled": True}]
                if self.devices_present:
                    items.insert(0, {"itemName": "Elgato 4K S", "itemValue": "elgato-uid", "itemEnabled": True})
                return {"propertyItems": items}
            if p == "device_id":
                items = [{"itemName": "Jump Desktop Audio", "itemValue": "jd", "itemEnabled": True}]
                if self.devices_present:
                    items.append({"itemName": "Elgato 4K S", "itemValue": "elgato-audio", "itemEnabled": True})
                return {"propertyItems": items}
            if p == "preset":
                return {"propertyItems": [{"itemName": "3840x2160", "itemValue": "AVCaptureSessionPreset3840x2160", "itemEnabled": True}]}
            return {"propertyItems": []}
        if t in ("SetInputSettings", "SetSceneItemTransform", "SetInputMute"):
            return None
        if t == "GetSceneItemId":
            return {"sceneItemId": 1}
        if t == "GetSpecialInputs":
            return {"desktop1": None, "desktop2": None, "mic1": "マイク/AUX", "mic2": None,
                    "mic3": None, "mic4": None}
        if t == "OpenSourceProjector":
            if "projectorGeometry" in d:
                raise RuntimeError("projectorGeometry must not be sent with monitorIndex")
            return None
        if t == "GetSourceScreenshot":
            return {"imageData": "data:image/jpg;base64," + self._shot(d["imageWidth"], d["imageHeight"])}
        if t == "GetVideoSettings":
            return {"baseWidth": 3840, "baseHeight": 2160, "outputWidth": 3840,
                    "outputHeight": 2160, "fpsNumerator": 30, "fpsDenominator": 1}
        raise RuntimeError(f"fake OBS: unsupported request {t}")

    def _shot(self, w, h):
        from PIL import Image
        if self.picture == "black":
            img = Image.new("L", (w, h), 5)
        elif self.picture == "static":
            img = Image.new("L", (w, h), 120)
        else:
            img = Image.effect_noise((w, h), 80).point(lambda v: min(255, v + 40))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=60)
        return base64.b64encode(buf.getvalue()).decode()


VIDEO_IN = "Elgato 映像"
AUDIO_IN = "Elgato 音声"

if __name__ == "__main__":
    f = FakeOBS()
    f.start()
    print("fake OBS listening on 4455")
    while True:
        time.sleep(1)
