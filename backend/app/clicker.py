import json
from collections import Counter
from datetime import datetime

from sqlalchemy.dialects.postgresql import insert

from . import models
from .database import SessionLocal
from .queueing import QUEUE, connect, declare_queues


def save_batch(events):
    unique_events = {event["event_id"]: event for event in events}
    if not unique_events:
        return

    with SessionLocal.begin() as db:
        statement = insert(models.ProcessedEvent).values([
            {"consumer": QUEUE, "event_id": event_id}
            for event_id in sorted(unique_events)
        ]).on_conflict_do_nothing().returning(models.ProcessedEvent.event_id)

        event_ids = db.scalars(statement).all()
        if not event_ids:
            return
        link_ids = {unique_events[event_id]["payload"]["link_id"] for event_id in event_ids}
        existing_links = {
            row.id for row in db.query(models.Link.id).filter(models.Link.id.in_(link_ids)).order_by(
                models.Link.id,
            ).with_for_update().all()
        }
        clicks = []

        for event_id in event_ids:
            event = unique_events[event_id]
            payload = event["payload"]
            if payload["link_id"] not in existing_links:
                continue

            clicks.append(models.Clicks(
                event_id=event_id,
                link_id=payload["link_id"],
                clicked_at=datetime.fromisoformat(event["occurred_at"]),
                referrer=payload["referrer"],
                iphash=payload["iphash"],
            ))

        db.add_all(clicks)

        counts = Counter(click.link_id for click in clicks)

        for link_id, count in sorted(counts.items()):
            db.query(models.Link).filter_by(id=link_id).update({
                models.Link.clicks: models.Link.clicks + count,
            })


def run_worker():
    connection = connect()
    channel = connection.channel()

    declare_queues(channel)
    channel.basic_qos(prefetch_count=200)

    batch = []
    last_tag = None

    print("Click worker started")

    for delivery, _, message_body in channel.consume(
        QUEUE,
        auto_ack=False,
        inactivity_timeout=1,
    ):
        if delivery is not None:
            batch.append(json.loads(message_body))
            last_tag = delivery.delivery_tag

        if batch and (len(batch) >= 200 or delivery is None):
            save_batch(batch)
            channel.basic_ack(delivery_tag=last_tag, multiple=True)
            print(f"Processed {len(batch)} events")
            batch.clear()


if __name__ == "__main__":
    run_worker()
