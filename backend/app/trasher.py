import json
import time
from datetime import datetime

from minio.error import MinioException
from sqlalchemy.exc import SQLAlchemyError
from urllib3.exceptions import HTTPError

from . import models
from .database import SessionLocal
from .messenger import claim_event
from .queueing import TRASH_ERASE_QUEUE, connect, declare_queues
from .routers.link import bucket, client


def erase_link(event):
    payload = event["payload"]
    trashed_at = datetime.fromisoformat(payload["trashed_at"])

    with SessionLocal.begin() as db:
        if not claim_event(db, TRASH_ERASE_QUEUE, event["event_id"]):
            return

        link = db.get(models.Link, payload["link_id"], with_for_update=True)
        if link is None or link.trashed_at != trashed_at:
            return

        db.query(models.Clicks).filter_by(link_id=link.id).delete(synchronize_session=False)
        db.query(models.LinkEdit).filter_by(link_id=link.id).delete(synchronize_session=False)
        db.query(models.Linkshare).filter_by(link_id=link.id).delete(synchronize_session=False)
        client.remove_object(bucket, link.short_url)
        db.delete(link)


def run_worker():
    with connect() as connection:
        channel = connection.channel()
        declare_queues(channel)
        channel.basic_qos(prefetch_count=1)
        print("Trash erase worker started", flush=True)

        for delivery, _, body in channel.consume(TRASH_ERASE_QUEUE, auto_ack=False):
            try:
                erase_link(json.loads(body))
            except (KeyError, ValueError, TypeError) as error:
                print(f"Invalid erase event: {error}", flush=True)
                channel.basic_reject(delivery_tag=delivery.delivery_tag, requeue=False)
                continue
            except (SQLAlchemyError, MinioException, HTTPError, OSError) as error:
                print(f"Could not erase link: {error}", flush=True)
                time.sleep(2)
                channel.basic_nack(delivery_tag=delivery.delivery_tag, requeue=True)
                continue

            channel.basic_ack(delivery_tag=delivery.delivery_tag)


if __name__ == "__main__":
    run_worker()
