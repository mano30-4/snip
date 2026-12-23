import json
import os
import pika

from threading import local

EXCHANGE = "snip.clicks"
QUEUE = "clicks.write"
ROUTING_KEY = "click.recorded"
REPORT_QUEUE = "reports.build"
REPORT_DLQ = "reports.build.dlq"
REPORT_RETRIES = [
    (f"reports.build.retry.{seconds}s", seconds * 1000)
    for seconds in map(int, os.getenv("SNIP_REPORT_RETRY_SECONDS", "30,120,600").split(","))
]

EVENTS_EXCHANGE = "snip.events"
NOTIFY_QUEUE = "notify.inapp"
EMAIL_QUEUE = "email.send"
AUDIT_QUEUE = "audit.write"
EMAIL_DLQ = "email.dlq"
SECURITY_EMAIL_TYPES = ("otp.requested", "password.reset_requested")
EMAIL_RETRIES = [
    (f"email.send.retry.{seconds}s", seconds * 1000)
    for seconds in map(int, os.getenv("SNIP_EMAIL_RETRY_SECONDS", "10,60,600").split(","))
]

DELAY_EXCHANGE = "snip.delay"
TRASH_DELAY_SECONDS = int(os.getenv("SNIP_TRASH_DELAY_SECONDS", str(30 * 24 * 60 * 60)))
TRASH_DELAY_QUEUE = f"trash.delay.{TRASH_DELAY_SECONDS}s"
TRASH_ERASE_QUEUE = "trash.erase"
TRASH_ERASE_DLQ = "trash.erase.dlq"

state = local()


def connect():
    return pika.BlockingConnection(
        pika.ConnectionParameters(host="localhost")
    )


def declare_queues(channel):
    channel.exchange_declare(
        exchange=EXCHANGE,
        exchange_type="direct",
        durable=True
    )

    channel.queue_declare(queue=QUEUE, durable=True)

    channel.queue_bind(
        exchange=EXCHANGE,
        queue=QUEUE,
        routing_key=ROUTING_KEY
    )

    declare_report_queues(channel)
    declare_event_queues(channel)
    declare_trash_queues(channel)


def declare_report_queues(channel):
    channel.queue_declare(queue=REPORT_DLQ, durable=True)
    channel.queue_declare(
        queue=REPORT_QUEUE,
        durable=True,
        arguments={
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": REPORT_DLQ,
        },
    )

    for queue, delay in REPORT_RETRIES:
        channel.queue_declare(
            queue=queue,
            durable=True,
            arguments={
                "x-message-ttl": delay,
                "x-dead-letter-exchange": "",
                "x-dead-letter-routing-key": REPORT_QUEUE,
            },
        )


def declare_event_queues(channel):
    channel.exchange_declare(exchange=EVENTS_EXCHANGE, exchange_type="topic", durable=True)

    for queue, dead_letter_queue in (
        (NOTIFY_QUEUE, "notify.inapp.dlq"), (AUDIT_QUEUE, "audit.write.dlq"), (EMAIL_QUEUE, EMAIL_DLQ),
    ):
        channel.queue_declare(queue=dead_letter_queue, durable=True)
        arguments = {"x-dead-letter-exchange": "", "x-dead-letter-routing-key": dead_letter_queue}
        if queue == EMAIL_QUEUE:
            arguments["x-max-priority"] = 10
        channel.queue_declare(queue=queue, durable=True, arguments=arguments)
        channel.queue_bind(exchange=EVENTS_EXCHANGE, queue=queue, routing_key="link.shared")

    for queue in (NOTIFY_QUEUE, EMAIL_QUEUE):
        channel.queue_bind(exchange=EVENTS_EXCHANGE, queue=queue, routing_key="report.ready")

    for queue in (EMAIL_QUEUE, AUDIT_QUEUE):
        channel.queue_bind(exchange=EVENTS_EXCHANGE, queue=queue, routing_key="user.invited")

    for event_type in SECURITY_EMAIL_TYPES:
        channel.queue_bind(exchange=EVENTS_EXCHANGE, queue=EMAIL_QUEUE, routing_key=event_type)
    channel.queue_bind(exchange=EVENTS_EXCHANGE, queue=AUDIT_QUEUE, routing_key="password.reset_requested")

    for queue, delay in EMAIL_RETRIES:
        channel.queue_declare(queue=queue, durable=True, arguments={
            "x-message-ttl": delay,
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": EMAIL_QUEUE,
        })


def declare_trash_queues(channel):
    channel.exchange_declare(exchange=DELAY_EXCHANGE, exchange_type="direct", durable=True)
    channel.queue_declare(queue=TRASH_ERASE_DLQ, durable=True)
    channel.queue_declare(queue=TRASH_ERASE_QUEUE, durable=True, arguments={
        "x-dead-letter-exchange": "",
        "x-dead-letter-routing-key": TRASH_ERASE_DLQ,
    })
    channel.queue_declare(queue=TRASH_DELAY_QUEUE, durable=True, arguments={
        "x-message-ttl": TRASH_DELAY_SECONDS * 1000,
        "x-dead-letter-exchange": "",
        "x-dead-letter-routing-key": TRASH_ERASE_QUEUE,
    })
    channel.queue_bind(exchange=DELAY_EXCHANGE, queue=TRASH_DELAY_QUEUE, routing_key=TRASH_DELAY_QUEUE)


def get_publish_channel():
    channel = getattr(state, "channel", None)

    if channel is None or channel.is_closed:
        state.connection = connect()
        channel = state.connection.channel()

        declare_queues(channel)
        channel.confirm_delivery()

        state.channel = channel

    return channel


def publish_message(channel, exchange, routing_key, event, headers=None, priority=None):
    channel.basic_publish(
        exchange=exchange,
        routing_key=routing_key,
        body=json.dumps(event),
        mandatory=True,
        properties=pika.BasicProperties(
            delivery_mode=2,
            content_type="application/json",
            headers=headers or {},
            priority=priority,
        )
    )


def publish_click(event):
    publish_message(get_publish_channel(), EXCHANGE, ROUTING_KEY, event)


def publish_report(event):
    publish_message(get_publish_channel(), "", REPORT_QUEUE, event)


def publish_event(event, priority=1, channel=None):
    publish_message(channel or get_publish_channel(), EVENTS_EXCHANGE, event["type"], event, priority=priority)


def publish_trash(event):
    publish_message(get_publish_channel(), DELAY_EXCHANGE, TRASH_DELAY_QUEUE, event)
