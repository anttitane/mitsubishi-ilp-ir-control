import logging
import os
from datetime import datetime

logger = logging.getLogger(__name__)


class TemperatureSensor:
    """Temperature sensor using DS1820 1-wire sensor (kernel modules loaded at boot)."""

    def __init__(self, device_path, enabled=True, refresh_interval=60):
        """Initialize the temperature sensor.

        Note: 1-wire kernel modules (`w1-gpio`, `w1-therm`) must be enabled at boot
        via `/boot/firmware/config.txt` (`dtoverlay=w1-gpio`) so the service can run
        without root privileges.
        """
        self.device_path = device_path
        self.enabled = enabled
        self.refresh_interval = refresh_interval
        self.last_reading = None
        self.last_reading_time = None

    def read_temperature(self, force=False):
        """Read temperature from the sensor.

        Returns:
            float: Temperature in Celsius or None if reading fails.
        """
        if not self.enabled:
            logger.debug("Temperature sensor is disabled")
            return None

        # Return cached reading if available and not expired
        if not force and self.last_reading is not None and self.refresh_interval > 0:
            time_since_last_reading = (datetime.now() - self.last_reading_time).total_seconds()
            if time_since_last_reading < self.refresh_interval:
                logger.debug("Returning cached temperature: %s°C", self.last_reading)
                return self.last_reading

        try:
            device_file = os.path.join(self.device_path, "w1_slave")
            with open(device_file, "r", encoding="utf-8") as f:
                lines = f.readlines()

            if len(lines) >= 2 and "YES" in lines[0]:
                temp_pos = lines[1].find("t=")
                if temp_pos != -1:
                    temp_string = lines[1][temp_pos + 2 :].strip()
                    temp_c = float(temp_string) / 1000.0

                    self.last_reading = temp_c
                    self.last_reading_time = datetime.now()

                    logger.debug("Temperature reading: %s°C", temp_c)
                    return temp_c

            logger.warning("Invalid temperature reading from sensor")
            return None

        except FileNotFoundError:
            logger.error("Temperature sensor not found at: %s", self.device_path)
            return None
        except Exception:
            logger.exception("Error reading temperature sensor")
            return None
