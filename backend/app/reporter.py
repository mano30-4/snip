import csv
import hashlib
import json
from datetime import UTC, datetime, time, timedelta
from io import BytesIO, StringIO

import ulid
from fastapi import HTTPException
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import and_, func
from sqlalchemy.dialects.postgresql import insert

from . import models, schemas
from .database import SessionLocal
from .queueing import REPORT_DLQ, REPORT_QUEUE, REPORT_RETRIES, connect, declare_queues, publish_event, publish_message
from .routers.link import bucket, client
from .routers.report import report_links_for_user


def generate_file(rows, report):
    if report.format == "csv":
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(["Short URL", "Clicks"])
        writer.writerows(rows)
        return output.getvalue().encode("utf-8")

    output = BytesIO()
    styles = getSampleStyleSheet()
    story = [
        Paragraph("Snip click analytics", styles["Title"]),
        Paragraph(f"{report.start_date} to {report.end_date} · Total clicks: {sum(count for _, count in rows)}", styles["Normal"]),
        Spacer(1, 18),
    ]

    if rows:
        chart_rows = rows[:8]
        maximum = max(1, max(count for _, count in chart_rows))
        chart = Drawing(400, 24 * len(chart_rows))
        for index, (short_url, count) in enumerate(chart_rows):
            y = chart.height - (index + 1) * 24 + 5
            chart.add(String(0, y + 3, short_url, fontSize=9))
            width = 245 * count / maximum
            chart.add(Rect(125, y, width, 13, fillColor=colors.HexColor("#4937d1"), strokeColor=None))
            chart.add(String(130 + width, y + 3, str(count), fontSize=9))
        story.extend([Paragraph("Top links by clicks", styles["Heading2"]), chart, Spacer(1, 18)])

    table = Table([["Short URL", "Clicks"], *rows], colWidths=[300, 90], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111827")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f6fa")]),
        ("ALIGN", (1, 1), (1, -1), "RIGHT"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.append(table)
    SimpleDocTemplate(output).build(story)
    return output.getvalue()


def build_report(event):
    report_id = event["payload"]["report_id"]

    with SessionLocal.begin() as db:
        report = db.get(models.Report, report_id, with_for_update=True)
        if report is None or report.status in ("ready", "failed"):
            return
        report.status = "running"

    with SessionLocal.begin() as db:
        report = db.get(models.Report, report_id, with_for_update=True)
        if report.status in ("ready", "failed"):
            return

        user = db.get(models.Employee, report.requested_by)
        if user.status != schemas.UserStatus.ACTIVE:
            raise HTTPException(status_code=403, detail="Report requester is inactive")

        link_ids = report_links_for_user(user, report.workspace_id, db).with_entities(models.Link.id)
        start = datetime.combine(report.start_date, time.min, tzinfo=UTC)
        end = datetime.combine(report.end_date + timedelta(days=1), time.min, tzinfo=UTC)

        click_count = func.count(models.Clicks.id)
        rows = db.query(models.Link.short_url, click_count).outerjoin(
            models.Clicks,
            and_(models.Clicks.link_id == models.Link.id, models.Clicks.clicked_at >= start, models.Clicks.clicked_at < end),
        ).filter(models.Link.id.in_(link_ids)).group_by(
            models.Link.id, models.Link.short_url
        ).order_by(click_count.desc(), models.Link.id).all()

        content = generate_file(rows, report)
        client.put_object(
            bucket_name=bucket,
            object_name=f"reports/{report.id}.{report.format}",
            data=BytesIO(content),
            length=len(content),
            content_type="application/pdf" if report.format == "pdf" else "text/csv",
        )
        report.status = "ready"
        report.expires_at = datetime.now(UTC) + timedelta(days=7)
        db.execute(insert(models.ProcessedEvent).values(
            consumer=REPORT_QUEUE, event_id=event["event_id"],
        ).on_conflict_do_nothing())


def report_ready_event(event):
    with SessionLocal() as db:
        report = db.get(models.Report, event["payload"]["report_id"])
        if report is None or report.status != "ready":
            return None
        user = db.get(models.Employee, report.requested_by)
        ready_id = event["payload"].get("ready_event_id")
        if not ready_id:
            original = ulid.from_str(event["event_id"]).bytes
            ready_id = str(ulid.from_bytes(original[:6] + hashlib.sha256(original + b"report.ready").digest()[:10]))
        return {
            "event_id": ready_id, "type": "report.ready", "company_id": user.tenant_id,
            "occurred_at": (report.expires_at - timedelta(days=7)).isoformat(),
            "payload": {
                "recipient_id": user.id, "recipient_email": user.email,
                "report_id": report.id, "format": report.format,
                "start_date": report.start_date.isoformat(), "end_date": report.end_date.isoformat(),
                "link": "/reports/dashboard",
                "email_link": event["payload"].get("email_link", "http://localhost:8001/reports/dashboard"),
            },
        }


def run_worker():
    with connect() as connection:
        channel = connection.channel()
        declare_queues(channel)
        channel.confirm_delivery()
        channel.basic_qos(prefetch_count=1)

        print("Report worker started", flush=True)

        for delivery, properties, body in channel.consume(REPORT_QUEUE, auto_ack=False):
            try:
                event = json.loads(body)
                report_id = event["payload"]["report_id"]
                attempt = int((properties.headers or {}).get("attempt", 0))
            except (ValueError, TypeError, KeyError):
                channel.basic_reject(delivery_tag=delivery.delivery_tag, requeue=False)
                continue

            try:
                build_report(event)
            except Exception as error:
                headers = {"attempt": attempt + 1, "failure_reason": str(error)[:500]}
                with SessionLocal.begin() as db:
                    report = db.get(models.Report, report_id, with_for_update=True)
                    if report and report.status not in ("ready", "failed"):
                        if attempt < len(REPORT_RETRIES):
                            retry_queue, _ = REPORT_RETRIES[attempt]
                            publish_message(channel, "", retry_queue, event, headers)
                            report.status = "queued"
                        else:
                            publish_message(channel, "", REPORT_DLQ, event, headers)
                            report.status = "failed"
                print(f"Report {report_id} failed on attempt {attempt + 1}: {error}", flush=True)
            else:
                ready = report_ready_event(event)
                if ready:
                    publish_event(ready, priority=1, channel=channel)

            channel.basic_ack(delivery_tag=delivery.delivery_tag)


if __name__ == "__main__":
    run_worker()
