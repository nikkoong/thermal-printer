from __future__ import annotations

import asyncio
import time

import pytest
from PIL import Image

from thermal.config import Config
from thermal.history import HistoryStore
from thermal.print_queue import PrintQueue, QueuedPrint
from thermal.printer import PrinterManager
from thermal.render import PrintRequest
from thermal.service import create_app
from thermal.transports import LuckBleTransport, MockTransport, PrinterNotReady, TransportError


class FlakyPrinter(MockTransport):
    """Raises the given errors in turn, then works."""

    def __init__(self, tmp_path, *, connect=(), printing=()) -> None:
        super().__init__(Config(transport="mock"), output_dir=tmp_path / "out")
        self.connect_errors = list(connect)
        self.print_errors = list(printing)
        self.prints = 0

    async def connect(self) -> None:
        if self.connect_errors:
            raise self.connect_errors.pop(0)
        await super().connect()

    async def print_image(self, image, **kwargs):
        if self.print_errors and (error := self.print_errors.pop(0)):
            raise error
        self.prints += 1
        return await super().print_image(image, **kwargs)


@pytest.fixture
async def queue_for(tmp_path, monkeypatch):
    monkeypatch.setattr("thermal.print_queue.RETRY_SECONDS", 0.01)
    queues = []

    def make(printer):
        manager = PrinterManager(Config(transport="mock"), history=HistoryStore(tmp_path / "h"))
        manager._make_transport = lambda name=None: printer
        manager._last_print_at = -10
        queue = PrintQueue(manager)
        queue.start()
        queues.append(queue)
        return queue

    yield make
    for queue in queues:
        await queue.stop()


def note(**kwargs) -> QueuedPrint:
    return QueuedPrint(title="", make_request=lambda: PrintRequest(message="hi"), **kwargs)


async def until(check) -> None:
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.005)


async def test_waits_for_a_sleeping_printer(queue_for, tmp_path) -> None:
    printer = FlakyPrinter(tmp_path, connect=[PrinterNotReady("asleep")] * 3)
    queue = queue_for(printer)
    item = queue.add(note())
    await until(lambda: item.message == "asleep")
    await until(lambda: item.state == "done")
    assert printer.prints == 1


async def test_out_of_paper_is_retried_without_a_failed_job(queue_for, tmp_path) -> None:
    printer = FlakyPrinter(tmp_path, printing=[PrinterNotReady("no paper")])
    queue = queue_for(printer)
    item = queue.add(note())
    await until(lambda: item.state == "done")
    assert len(queue.manager.history.list()) == 1


async def test_nothing_is_retried_once_paper_has_moved(queue_for, tmp_path) -> None:
    printer = FlakyPrinter(tmp_path, printing=[None, PrinterNotReady("no paper")])
    queue = queue_for(printer)
    item = queue.add(note(copies=2))
    following = queue.add(note())
    await until(lambda: following.state == "done")
    assert item.state == "failed"
    assert printer.prints == 2


async def test_permanent_errors_fail_straight_away(queue_for, tmp_path) -> None:
    queue = queue_for(FlakyPrinter(tmp_path, connect=[TransportError("two printers")]))
    item = queue.add(note())
    await until(lambda: item.state == "failed")
    assert item.message == "two printers"


async def test_cancelled_prints_never_print(queue_for, tmp_path) -> None:
    printer = FlakyPrinter(tmp_path, connect=[PrinterNotReady("asleep")] * 5)
    queue = queue_for(printer)
    item = queue.add(note())
    await until(lambda: item.message)
    assert queue.cancel(item.id)
    following = queue.add(note())
    await until(lambda: following.state == "done")
    assert item.state == "cancelled"
    assert printer.prints == 1


async def test_gives_up_eventually(queue_for, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("thermal.print_queue.GIVE_UP_SECONDS", 0)
    queue = queue_for(FlakyPrinter(tmp_path, connect=[PrinterNotReady("asleep")] * 5))
    item = queue.add(note())
    await until(lambda: item.state == "failed")


async def test_finding_a_printer_accepts_its_name_at_a_new_address(monkeypatch) -> None:
    class Found:
        address, name = "NEW-ADDRESS", "MXW01"

    class Advertisement:
        local_name = "MXW01"

    async def find(check, timeout):
        return Found if check(Found, Advertisement) else None

    monkeypatch.setattr("thermal.transports.luck.BleakScanner.find_device_by_filter", find)
    known = LuckBleTransport(Config(device_name="MXW01", device_address="OLD-ADDRESS"))
    assert await known._find_device() is Found
    other = LuckBleTransport(Config(device_name="Other", device_address="OLD-ADDRESS"))
    with pytest.raises(PrinterNotReady):
        await other._find_device()


def _print(client, body) -> dict:
    item = client.post("/api/queue", json=body)
    assert item.status_code == 200, item.text
    for _ in range(200):
        for entry in client.get("/api/queue").json()["items"]:
            if entry["id"] == item.json()["id"] and entry["state"] == "done":
                return entry["job"]
        time.sleep(0.02)
    raise AssertionError("never printed")


def test_print_again_save_and_delete(tmp_path, local_client) -> None:
    app = create_app(config=Config(transport="mock"), mock=True, data_dir=tmp_path)
    with local_client(app) as client:
        job = _print(client, {"message": "again", "title": "Hi", "darkness": 5})
        url = f"/api/jobs/{job['id']}"
        stored = client.get(f"{url}/request").json()
        assert stored["title"] == "Hi"
        assert "darkness" not in stored
        assert client.post(f"{url}/print").status_code == 200

        assert client.patch(url, json={"saved": True}).json()["saved"] is True
        _print(client, {"message": "newer"})
        listed = client.get("/api/history?limit=1").json()["jobs"]
        assert job["id"] in {entry["id"] for entry in listed}

        assert client.delete(url).status_code == 200
        assert client.get(f"{url}/preview.png").status_code == 404
        assert not list((tmp_path / "history").glob(f"{job['id']}*"))
        assert client.post("/api/queue", json={}).status_code == 422


def test_saved_prints_survive_pruning(tmp_path) -> None:
    store = HistoryStore(tmp_path)
    image = Image.new("1", (8, 8), 1)
    jobs = [
        store.save(image, title="", style="note", source=None, dry_run=False, printed=True)
        for _ in range(3)
    ]
    store.set_saved(jobs[0].id, True)
    store.prune(keep=0)
    assert [job.id for job in store.list()] == [jobs[0].id]


def test_other_apps_can_use_the_saved_text_settings(tmp_path, local_client) -> None:
    app = create_app(config=Config(transport="mock"), mock=True, data_dir=tmp_path)
    with local_client(app) as client:
        prefs = {"fontSize": "31", "textAlign": "center", "fontFamily": "", "autoFooter": False}
        client.patch("/api/config", json={"web_prefs": prefs})
        job = _print(client, {"message": "x", "saved_style": True, "text_align": "right"})
        stored = client.get(f"/api/jobs/{job['id']}/request").json()
        assert (stored["font_size"], stored["text_align"]) == (31, "right")
        assert stored["auto_footer"] is False
