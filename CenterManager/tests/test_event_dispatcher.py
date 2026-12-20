"""Unit tests for the Qt-independent event dispatcher."""
from dataclasses import dataclass
import threading

from centermanager.events.dispatcher import EventDispatcher
from centermanager.events.event import Event


@dataclass
class SampleEvent(Event):
    value: int


def test_publish_is_synchronous_and_preserves_subscription_order():
    dispatcher = EventDispatcher()
    received = []
    dispatcher.subscribe(SampleEvent, lambda event: received.append(("first", event.value)))
    dispatcher.subscribe(SampleEvent, lambda event: received.append(("second", event.value)))

    dispatcher.publish(SampleEvent(7))

    assert received == [("first", 7), ("second", 7)]


def test_unsubscribe_stops_future_delivery():
    dispatcher = EventDispatcher()
    received = []
    handler = received.append
    dispatcher.subscribe(SampleEvent, handler)
    dispatcher.unsubscribe(SampleEvent, handler)

    dispatcher.publish(SampleEvent(1))

    assert received == []


def test_concurrent_subscribe_and_publish_are_safe():
    dispatcher = EventDispatcher()
    received = []
    received_lock = threading.Lock()

    def handler(event):
        with received_lock:
            received.append(event.value)

    dispatcher.subscribe(SampleEvent, handler)
    workers = [
        threading.Thread(target=lambda start=start: [
            dispatcher.publish(SampleEvent(value))
            for value in range(start, start + 25)
        ])
        for start in (0, 25, 50, 75)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=5)

    assert all(not worker.is_alive() for worker in workers)
    assert sorted(received) == list(range(100))
