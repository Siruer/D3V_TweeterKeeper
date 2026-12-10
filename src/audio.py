# -*- coding: utf-8 -*-
"""音频层：正弦波引擎（sounddevice/WASAPI）与系统音量读取（pycaw）。"""

import math
import threading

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


def default_output_signature():
    """当前默认输出设备签名；睡眠唤醒后默认设备常被系统切换，靠它发现。"""
    try:
        info = sd.query_devices(kind="output")
        return f"{info.get('name', '')}|{info.get('hostapi', '')}"
    except Exception:
        return None


class AudioEngine:
    """持续输出指定频率正弦波；音量支持小数百分比（PWM 平滑联动需要）。

    内置看门狗：设备切换 / 睡眠唤醒 / 被独占 / 驱动重启等导致输出流停摆时，
    自动重建流（打开当前默认设备），无需重启程序即可恢复。
    """

    WATCHDOG_INTERVAL = 3.0  # 秒；心跳未推进即判定流已死

    def __init__(self):
        self._volume = 0.10
        self._muted = False
        self._stream = None
        self._phase = 0.0
        self._frequency = float(DEFAULT_FREQUENCY)
        self._phase_inc = 2.0 * math.pi * self._frequency / SAMPLE_RATE
        self._cb_count = 0                 # 回调心跳：设备存活时持续自增
        self._device_sig = None            # 打开流时的默认设备签名
        self._lock = threading.RLock()
        self._running = False
        self._stop_watchdog = threading.Event()
        self._watchdog_thread = None
        self.on_restart = None             # 可选回调 (ok, was_active, stalled)，用于日志

    def _callback(self, outdata: np.ndarray, frames: int, time_info, status):
        # 心跳只统计"成功产出"的回调：持续异常会被看门狗判为停摆并重建流
        try:
            if self._muted or self._volume == 0.0:
                outdata[:] = 0
                self._cb_count += 1
                return
            amp = self._volume * 0.7071
            phases = self._phase + self._phase_inc * np.arange(frames)
            mono = (amp * np.sin(phases)).astype(np.float32)
            self._phase = math.fmod(self._phase + self._phase_inc * frames, 2.0 * math.pi)
            outdata[:, 0] = mono
            outdata[:, 1] = mono
            self._cb_count += 1
        except Exception:
            try:
                outdata[:] = 0
            except Exception:
                pass

    def _open_stream(self):
        stream = sd.OutputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            blocksize=BLOCKSIZE,
            callback=self._callback,
        )
        stream.start()
        return stream

    def _close_stream_locked(self):
        if self._stream is not None:
            try:
                self._stream.abort()
            except Exception:
                pass
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def start(self):
        with self._lock:
            self._running = True
            self._close_stream_locked()
            self._stream = self._open_stream()
            self._device_sig = default_output_signature()
        self._stop_watchdog.clear()
        if self._watchdog_thread is None or not self._watchdog_thread.is_alive():
            self._watchdog_thread = threading.Thread(target=self._watchdog_loop, daemon=True)
            self._watchdog_thread.start()

    def restart(self):
        """重建输出流；失败时兜底重置 PortAudio 再试一次（应对睡眠唤醒）。"""
        with self._lock:
            if not self._running:
                return False
            self._close_stream_locked()
            self._phase = 0.0
            try:
                self._stream = self._open_stream()
                self._device_sig = default_output_signature()
                return True
            except Exception:
                self._stream = None
            try:
                sd._terminate()
                sd._initialize()
            except Exception:
                pass
            try:
                self._stream = self._open_stream()
                self._device_sig = default_output_signature()
                return True
            except Exception:
                self._stream = None
                return False

    def _tick(self, last_count):
        """单次看门狗判断：返回 (新心跳基准, 重启原因或 None)。"""
        with self._lock:
            if not self._running:
                return last_count, None
            stream = self._stream
            count = self._cb_count
            device_sig = self._device_sig
            try:
                active = stream is not None and stream.active
            except Exception:
                active = False

        stalled = (last_count is not None and count == last_count)
        current_sig = default_output_signature()
        device_changed = bool(device_sig) and bool(current_sig) and current_sig != device_sig

        if not active:
            return count, "inactive"
        if stalled:
            return count, "stalled"
        if device_changed:
            return count, "device-changed"
        return count, None

    def _watchdog_loop(self):
        last_count = None
        while not self._stop_watchdog.wait(self.WATCHDOG_INTERVAL):
            last_count, reason = self._tick(last_count)
            if reason is None:
                continue
            ok = self.restart()
            if self.on_restart:
                try:
                    self.on_restart(ok, reason != "inactive", reason == "stalled", reason)
                except Exception:
                    pass
            last_count = self._cb_count  # 重建后重置基准，避免连续误判

    def stop(self):
        self._running = False
        self._stop_watchdog.set()
        with self._lock:
            self._close_stream_locked()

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
