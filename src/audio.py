# -*- coding: utf-8 -*-
"""音频层：正弦波引擎（sounddevice/WASAPI）与系统音量读取（pycaw）。"""

import math

import numpy as np
import sounddevice as sd

from constants import BLOCKSIZE, CHANNELS, DEFAULT_FREQUENCY, SAMPLE_RATE, SUPPORTED_FREQUENCIES

try:
    from ctypes import POINTER, cast
    from comtypes import CLSCTX_ALL, CoInitialize, CoUninitialize
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    SYSTEM_VOLUME_API_AVAILABLE = True
except Exception:
    POINTER = None
    cast = None
    CLSCTX_ALL = None
    CoInitialize = None
    CoUninitialize = None
    AudioUtilities = None
    IAudioEndpointVolume = None
    SYSTEM_VOLUME_API_AVAILABLE = False


class AudioEngine:
    """持续输出指定频率正弦波；音量支持小数百分比（PWM 平滑联动需要）。"""

    def __init__(self):
        self._volume = 0.10
        self._muted = False
        self._stream = None
        self._phase = 0.0
        self._frequency = float(DEFAULT_FREQUENCY)
        self._phase_inc = 2.0 * math.pi * self._frequency / SAMPLE_RATE

    def _callback(self, outdata: np.ndarray, frames: int, time_info, status):
        if self._muted or self._volume == 0.0:
            outdata[:] = 0
            return

        amp = self._volume * 0.7071
        phases = self._phase + self._phase_inc * np.arange(frames)
        mono = (amp * np.sin(phases)).astype(np.float32)
        self._phase = math.fmod(self._phase + self._phase_inc * frames, 2.0 * math.pi)

        outdata[:, 0] = mono
        outdata[:, 1] = mono

    def start(self):
        self._stream = sd.OutputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            blocksize=BLOCKSIZE,
            callback=self._callback,
        )
        self._stream.start()

    def stop(self):
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def set_volume(self, vol_pct):
        self._volume = max(0.0, min(100.0, float(vol_pct))) / 100.0

    def set_muted(self, muted: bool):
        self._muted = bool(muted)

    def set_frequency(self, hz: int):
        hz = int(hz)
        if hz not in SUPPORTED_FREQUENCIES:
            hz = DEFAULT_FREQUENCY
        self._frequency = float(hz)
        self._phase_inc = 2.0 * math.pi * self._frequency / SAMPLE_RATE
        self._phase = 0.0


class SystemVolumeReader:
    """读取 Windows 主音量百分比，端点失效时自动重建。"""

    def __init__(self):
        self._endpoint = None

    def reset(self):
        self._endpoint = None

    def _resolve_endpoint(self):
        device = AudioUtilities.GetSpeakers()
        endpoint = getattr(device, "EndpointVolume", None)
        if endpoint is not None:
            return endpoint

        activate_target = getattr(device, "Activate", None)
        if activate_target is None:
            activate_target = getattr(getattr(device, "dev", None), "Activate", None)
        if activate_target is None:
            raise RuntimeError(f"不支持的扬声器对象类型: {type(device).__name__}")

        interface = activate_target(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return cast(interface, POINTER(IAudioEndpointVolume))

    def _ensure_endpoint(self):
        if self._endpoint is None:
            self._endpoint = self._resolve_endpoint()

    def get_percent(self):
        last_error = None
        for _ in range(2):
            try:
                self._ensure_endpoint()
                scalar = float(self._endpoint.GetMasterVolumeLevelScalar())
                return max(0, min(100, int(round(scalar * 100.0))))
            except Exception as exc:
                last_error = exc
                self.reset()
        raise RuntimeError(str(last_error) if last_error else "unknown")
