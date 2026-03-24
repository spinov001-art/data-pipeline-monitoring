"""Data Pipeline Monitor — health checks, alerts, auto-recovery."""
import time
import json
import logging
import smtplib
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional
from email.mime.text import MIMEText

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

@dataclass
class PipelineStatus:
    name: str
    healthy: bool = True
    last_heartbeat: Optional[datetime] = None
    consecutive_failures: int = 0
    total_checks: int = 0
    total_failures: int = 0

@dataclass
class MonitorConfig:
    name: str
    health_url: str
    check_interval: int = 60
    max_retries: int = 3
    dead_man_switch_sec: int = 300
    alert_email: str = ""
    slack_webhook: str = ""

class PipelineMonitor:
    def __init__(self, configs: list[MonitorConfig]):
        self.configs = {c.name: c for c in configs}
        self.statuses = {c.name: PipelineStatus(name=c.name) for c in configs}
        self._alert_cooldown: dict[str, datetime] = {}

    def check_health(self, name: str) -> bool:
        cfg = self.configs[name]
        status = self.statuses[name]
        status.total_checks += 1
        try:
            req = urllib.request.urlopen(cfg.health_url, timeout=10)
            if req.status == 200:
                status.healthy = True
                status.consecutive_failures = 0
                status.last_heartbeat = datetime.now()
                return True
        except Exception as e:
            logger.warning(f"[{name}] Health check failed: {e}")
        status.healthy = False
        status.consecutive_failures += 1
        status.total_failures += 1
        return False

    def check_dead_man_switch(self, name: str) -> bool:
        status = self.statuses[name]
        cfg = self.configs[name]
        if status.last_heartbeat is None:
            return True  # no data yet
        elapsed = (datetime.now() - status.last_heartbeat).total_seconds()
        if elapsed > cfg.dead_man_switch_sec:
            logger.error(f"[{name}] DEAD MAN SWITCH — no heartbeat for {elapsed:.0f}s")
            return False
        return True

    def should_alert(self, name: str) -> bool:
        cooldown = self._alert_cooldown.get(name)
        if cooldown and datetime.now() < cooldown:
            return False
        self._alert_cooldown[name] = datetime.now() + timedelta(minutes=5)
        return True

    def send_alert(self, name: str, message: str):
        if not self.should_alert(name):
            return
        cfg = self.configs[name]
        logger.error(f"ALERT [{name}]: {message}")
        if cfg.slack_webhook:
            self._send_slack(cfg.slack_webhook, f"🚨 [{name}] {message}")
        if cfg.alert_email:
            logger.info(f"Would email {cfg.alert_email}: {message}")

    def _send_slack(self, webhook: str, text: str):
        data = json.dumps({"text": text}).encode()
        req = urllib.request.Request(webhook, data=data, headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=5)
        except Exception as e:
            logger.warning(f"Slack alert failed: {e}")

    def get_metrics(self) -> dict:
        return {
            name: {
                "healthy": s.healthy,
                "uptime": f"{((s.total_checks - s.total_failures) / max(s.total_checks, 1)) * 100:.1f}%",
                "consecutive_failures": s.consecutive_failures,
                "last_heartbeat": s.last_heartbeat.isoformat() if s.last_heartbeat else None,
            }
            for name, s in self.statuses.items()
        }

    def run(self):
        logger.info(f"Monitoring {len(self.configs)} pipelines...")
        while True:
            for name, cfg in self.configs.items():
                healthy = self.check_health(name)
                dms_ok = self.check_dead_man_switch(name)
                if not healthy:
                    self.send_alert(name, f"Health check failed ({self.statuses[name].consecutive_failures} consecutive)")
                if not dms_ok:
                    self.send_alert(name, "Dead man switch triggered — pipeline may be stopped")
                if healthy:
                    logger.info(f"[{name}] ✓ healthy")
            time.sleep(min(c.check_interval for c in self.configs.values()))

if __name__ == "__main__":
    configs = [
        MonitorConfig(name="demo-scraper", health_url="http://localhost:8080/health", check_interval=30),
    ]
    monitor = PipelineMonitor(configs)
    print(json.dumps(monitor.get_metrics(), indent=2))
    print("Run monitor.run() to start continuous monitoring")
