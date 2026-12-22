"""События панели для SSE: шина подписчиков и сторож изменений (только stdlib).

Bus — подписчик = очередь (одно SSE-соединение `GET /api/events`); publish(topics) рассылает всем
{"topics": [...], "ts": ...}. Очередь маленькая: медленный клиент получает свежее событие вместо старых.

Watcher — фоновый поток-сторож: пока есть подписчики, раз в interval зовёт probe() → {тема: подпись};
изменившиеся подписи → on_change(темы) (сервер сбрасывает свой кэш) и publish(темы). Без подписчиков
probe не зовётся (панель ничего не сверяет, пока страницу никто не смотрит); первый замер — только
запоминание подписей, без события. Темы страницы: tree (дерево, агенты, карточки, внимание), limits,
usage, mode, layouts.
"""
import queue
import threading
import time

HEARTBEAT_S = 15.0        # пустой комментарий SSE раз в 15 с: держит соединение живым через nginx (proxy_read_timeout 60 с)
WATCH_S = 1.0             # как часто сторож сверяет подписи, пока есть подписчики
IDLE_S = 0.3              # ожидание подписчика, когда подписчиков нет


class Bus:
    """Шина событий: подписчик — queue.Queue; publish кладёт сообщение всем."""

    def __init__(self):
        self._lock = threading.Lock()
        self._subs = set()

    def subscribe(self):
        q = queue.Queue(maxsize=16)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q):
        with self._lock:
            self._subs.discard(q)

    def count(self):
        with self._lock:
            return len(self._subs)

    def publish(self, topics, now=None):
        """Разослать {"topics": [...], "ts": ...} (темы — без повторов, в порядке передачи); вернуть сообщение."""
        ts = time.time() if now is None else now
        msg = {"topics": list(dict.fromkeys(topics)), "ts": round(ts, 3)}
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:                       # медленный клиент: выкинуть старое, положить свежее
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    pass
        return msg


class Watcher(threading.Thread):
    """Фоновый сторож изменений: probe() → {тема: подпись}; changed → on_change(темы) + Bus.publish(темы)."""

    def __init__(self, probe, bus, on_change=None, interval=WATCH_S, idle=IDLE_S):
        super().__init__(daemon=True, name="panel-watch")
        self.probe, self.bus, self.on_change = probe, bus, on_change
        self.interval, self.idle = interval, idle
        self._stop = threading.Event()
        self._last = None

    def stop(self):
        self._stop.set()

    def step(self):
        """Один замер: возвращает список сменившихся тем (и рассылает/сбрасывает при них). Зовётся и тестом."""
        cur = self.probe() or {}
        if not isinstance(cur, dict):
            cur = {}
        changed = []
        if self._last is not None:
            changed = [t for t, sig in cur.items() if self._last.get(t) != sig]
        self._last = cur
        if changed:
            if self.on_change:
                try:
                    self.on_change(changed)
                except Exception:
                    pass
            self.bus.publish(changed)
        return changed

    def run(self):
        while not self._stop.is_set():
            if self.bus.count() == 0:
                self._stop.wait(self.idle)
                continue
            try:
                self.step()
            except Exception:
                pass
            self._stop.wait(self.interval)
