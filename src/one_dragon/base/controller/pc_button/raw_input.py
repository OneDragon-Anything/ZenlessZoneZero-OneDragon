"""Windows 进程内共享的后台键鼠输入。消息窗口只解包，订阅者各自保序消费。"""
from __future__ import annotations

import atexit
import ctypes as c
import logging
import struct
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import ExitStack, contextmanager
from queue import SimpleQueue
from threading import Lock, Thread

import win32api
import win32con
import win32gui
import win32process
from pynput import keyboard
from pynput._util.win32 import KeyTranslator

KEYBOARD = 6
MOUSE = 2
_WM_INPUT = 0xFF
_HEADER = struct.Struct('@IIPP')
_SPECIAL = {key.value.vk: key for key in keyboard.Key}
_BUTTONS = ('left', 'right', 'middle', 'x1', 'x2')
Key = keyboard.Key | keyboard.KeyCode | str


class _Device(c.Structure):
    _fields_ = [('page', c.c_ushort), ('usage', c.c_ushort), ('flags', c.c_uint), ('target', c.c_void_p)]


_user = c.WinDLL('user32', use_last_error=True)
_register = _user.RegisterRawInputDevices
_register.argtypes = [c.POINTER(_Device), c.c_uint, c.c_uint]
_registered = _user.GetRegisteredRawInputDevices
_registered.argtypes = [c.POINTER(_Device), c.POINTER(c.c_uint), c.c_uint]
_read = _user.GetRawInputData
_read.argtypes = [c.c_void_p, c.c_uint, c.c_void_p, c.POINTER(c.c_uint), c.c_uint]


def _owners() -> dict[int, int | None]:
    count = c.c_uint()
    size = c.sizeof(_Device)
    if _registered(None, c.byref(count), size) == -1:
        raise c.WinError(c.get_last_error())
    if not count.value:
        return {}
    devices = (_Device * count.value)()
    n = _registered(devices, c.byref(count), size)
    if n == -1:
        raise c.WinError(c.get_last_error())
    return {d.usage: d.target for d in devices[:n] if d.page == 1}


def _change(usage: int, hwnd: int, *, remove: bool) -> None:
    owners = _owners()
    if remove:
        if owners.get(usage) != hwnd:
            return
        device = _Device(1, usage, 1, None)  # RIDEV_REMOVE 要求空窗口
    else:
        if usage in owners:
            raise RuntimeError(f'Raw Input 设备 {usage} 已由其他窗口注册')
        device = _Device(1, usage, 0x100, hwnd)  # INPUTSINK 保留前台传统输入
    if not _register(c.byref(device), 1, c.sizeof(device)):
        raise c.WinError(c.get_last_error())


class _ForegroundTranslator(KeyTranslator):
    # pynput 默认查询调用线程的布局，消息窗口线程没有前台应用的输入法状态。
    @contextmanager
    def _thread_input(self) -> Iterator[int]:
        target = win32gui.GetForegroundWindow()
        yield win32process.GetWindowThreadProcessId(target)[0] if target else 0


class _Decoder:
    def __init__(self) -> None:
        self.translator: _ForegroundTranslator = _ForegroundTranslator()
        self.down: dict[int, Key] = {}

    def decode(self, data: bytes) -> list[tuple[int, Key, bool]]:
        offset = _HEADER.size
        if len(data) < offset:
            return []
        kind, size, _, _ = _HEADER.unpack_from(data)
        if size != len(data):
            return []
        if kind == 0 and size >= offset + 24:
            flags = struct.unpack_from('<H', data, offset + 4)[0] & 0x3ff
            if not flags:
                return []
            return [(MOUSE, f'mouse_{_BUTTONS[i // 2]}', i % 2 == 0) for i in range(10) if flags & (1 << i)]
        if kind != 1 or size < offset + 16:
            return []
        scan, flags, _, vk = struct.unpack_from('<4H', data, offset)
        if vk in (0, 255) or scan == 255:
            return []
        if vk == 0x10:
            vk = 0xA1 if scan == 0x36 else 0xA0
        elif vk in (0x11, 0x12):
            vk = (0xA2 if vk == 0x11 else 0xA4) + int(bool(flags & 2))
        pressed = not flags & 1
        # 松开修饰键后标点可能变形，释放沿用首次按下的名称。
        if not pressed and vk in self.down:
            return [(KEYBOARD, self.down.pop(vk), False)]
        key = _SPECIAL.get(vk)
        if key is None:
            with self.translator._thread_input() as tid:
                if win32api.GetKeyboardLayout(tid) != self.translator._layout:
                    self.translator.update_layout()
            try:
                key = keyboard.KeyCode(**self.translator(vk, pressed))
            except (OSError, IndexError, KeyError):
                key = keyboard.KeyCode.from_vk(vk)
        if pressed:
            self.down.setdefault(vk, key)
        return [(KEYBOARD, key, pressed)]


class _Receiver:
    def __init__(self) -> None:
        self.lock: Lock = Lock()
        self.targets: dict[int, tuple[SimpleQueue, ...]] = {}
        self.window: Future[int] = Future()
        self.thread: Thread | None = None
        self.command: tuple[int, bool, Future] | None = None

    def _pump(self) -> None:
        try:
            decoder = _Decoder()
            hwnd = win32gui.CreateWindow('STATIC', '', 0, 0, 0, 0, 0, -3, 0, 0, None)
        except Exception as exc:
            self.window.set_exception(exc)
            return
        self.window.set_result(hwnd)
        buffer = c.create_string_buffer(_HEADER.size + 24)
        try:
            while True:
                result, msg = win32gui.GetMessage(0, 0, 0)
                if not result:
                    break
                if msg[1] == win32con.WM_APP and self.command is not None:
                    usage, remove, done = self.command
                    self.command = None
                    try:
                        _change(usage, hwnd, remove=remove)
                    except Exception as exc:
                        done.set_exception(exc)
                    else:
                        done.set_result(None)
                    continue
                try:
                    if msg[1] == _WM_INPUT:
                        size = c.c_uint(len(buffer))
                        n = _read(msg[3], 0x10000003, buffer, c.byref(size), _HEADER.size)
                        if 0 < n <= len(buffer):
                            for usage, key, pressed in decoder.decode(buffer.raw[:n]):
                                for queue in self.targets.get(usage, ()):
                                    queue.put((key, pressed))
                except (OSError, win32gui.error):
                    # 前台窗口可能在查询键盘布局时消失。
                    continue
                finally:
                    # STATIC 将 WM_INPUT 交给 DefWindowProc 清理前台输入。
                    win32gui.DispatchMessage(msg)
        finally:
            win32gui.DestroyWindow(hwnd)
            if self.command is not None:
                self.command[2].set_exception(RuntimeError('输入窗口已退出'))
                self.command = None

    def _configure(self, usage: int, remove: bool) -> None:
        # 调用者持有生命周期锁，窗口线程不取锁，避免关闭时相互等待。
        done = Future()
        self.command = (usage, remove, done)
        win32gui.PostMessage(self.window.result(), win32con.WM_APP, 0, 0)
        done.result()

    def add(self, usage: int, queue: SimpleQueue) -> None:
        if not self.targets:
            self.window = Future()
            self.thread = Thread(target=self._pump, daemon=True, name='od_raw_input')
            self.thread.start()
        try:
            if usage not in self.targets:
                self._configure(usage, False)
            self.targets[usage] = (*self.targets.get(usage, ()), queue)
        except Exception:
            self._close_if_empty()
            raise

    def remove(self, usage: int, queue: SimpleQueue) -> None:
        remaining = tuple(q for q in self.targets[usage] if q is not queue)
        if remaining:
            self.targets[usage] = remaining
        else:
            del self.targets[usage]
            try:
                self._configure(usage, True)
            finally:
                self._close_if_empty()

    def _close_if_empty(self) -> None:
        if not self.targets and self.thread is not None:
            if not self.window.exception() and self.thread.is_alive():
                win32api.PostThreadMessage(self.thread.native_id, win32con.WM_QUIT, 0, 0)
            self.thread.join()
            self.thread = None

    def shutdown(self) -> None:
        with self.lock:
            for usage, queues in self.targets.copy().items():
                for queue in queues:
                    self.remove(usage, queue)
                    queue.put(None)


_receiver = _Receiver()
atexit.register(_receiver.shutdown)


class Subscription:
    def __init__(self, usage: int | tuple[int, ...], callback: Callable[[Key, bool], None]) -> None:
        self.usages: tuple[int, ...] = (usage,) if isinstance(usage, int) else usage
        self.callback: Callable[[Key, bool], None] = callback
        self.queue: SimpleQueue | None = None

    @property
    def running(self) -> bool:
        return self.queue is not None

    def start(self) -> None:
        with _receiver.lock:
            if self.running:
                return
            queue = SimpleQueue()
            added = []
            try:
                for usage in self.usages:
                    _receiver.add(usage, queue)
                    added.append(usage)
                self.queue = queue
                Thread(target=self._consume, args=(queue,), daemon=True, name='od_input_callback').start()
            except Exception:
                self.queue = None
                for usage in added:
                    _receiver.remove(usage, queue)
                raise

    def _consume(self, queue: SimpleQueue) -> None:
        while (event := queue.get()) is not None and self.queue is queue:
            try:
                self.callback(*event)
            except Exception:
                logging.getLogger(__name__).error('输入订阅回调失败')

    def stop(self) -> None:
        with _receiver.lock:
            queue, self.queue = self.queue, None
            if queue is not None:
                queue.put(None)
                with ExitStack() as cleanup:
                    for usage in self.usages:
                        cleanup.callback(_receiver.remove, usage, queue)
