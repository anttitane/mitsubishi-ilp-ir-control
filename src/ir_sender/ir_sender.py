import os
import time
import pigpio


class LogLevel:
    ErrorsOnly = 0
    Minimal = 2
    Normal = 5
    Verbose = 10


# Since both NEC and RC-5 protocols use the same method for generating waveform,
# it can be put in a separate class and called from both protocol's classes.
class Wave_generator:
    def __init__(self, protocol, log_level=LogLevel.Minimal):
        self.protocol = protocol
        self.log_level = log_level
        self.pulses = []
        self.pulse_count = 0

    def __log(self, min_log_level, message):
        if min_log_level <= self.log_level:
            print(message)

    def add_pulse(self, gpioOn, gpioOff, usDelay):
        self.pulses.append(pigpio.pulse(gpioOn, gpioOff, int(usDelay)))
        self.pulse_count += 1

    # Pull the specified output pin low
    def zero(self, duration):
        self.__log(LogLevel.Verbose, "SPACE\t%s" % duration)
        self.add_pulse(0, 1 << self.protocol.master.gpio_pin, duration)

    # Protocol-agnostic square wave generator
    def one(self, duration):
        self.__log(LogLevel.Verbose, " MARK\t%s" % duration)
        period_time = 1000000.0 / self.protocol.frequency
        on_duration = int(round(period_time * self.protocol.duty_cycle))
        off_duration = int(round(period_time * (1.0 - self.protocol.duty_cycle)))
        total_periods = int(round(duration / period_time))
        total_pulses = total_periods * 2

        # Generate square wave on the specified output pin
        for i in range(total_pulses):
            if i % 2 == 0:
                self.add_pulse(1 << self.protocol.master.gpio_pin, 0, on_duration)
            else:
                self.add_pulse(0, 1 << self.protocol.master.gpio_pin, off_duration)


# NEC protocol class
class NEC:
    def __init__(
        self,
        master,
        log_level=LogLevel.Minimal,
        frequency=38000,
        duty_cycle=0.33,
        leading_pulse_duration=9000,
        leading_gap_duration=4500,
        one_pulse_duration=562,
        one_gap_duration=1686,
        zero_pulse_duration=562,
        zero_gap_duration=562,
        trailing_pulse_duration=562,
        trailing_gap_duration=0,
    ):
        self.master = master
        self.log_level = log_level
        self.wave_generator = Wave_generator(self, log_level)
        self.frequency = frequency  # in Hz, 38000 per specification
        self.duty_cycle = duty_cycle  # duty cycle of high state pulse
        self.leading_pulse_duration = leading_pulse_duration
        self.leading_gap_duration = leading_gap_duration
        self.one_pulse_duration = one_pulse_duration
        self.one_gap_duration = one_gap_duration
        self.zero_pulse_duration = zero_pulse_duration
        self.zero_gap_duration = zero_gap_duration
        self.trailing_pulse_duration = trailing_pulse_duration
        self.trailing_gap_duration = trailing_gap_duration
        self.__log(LogLevel.Minimal, "NEC protocol initialized")

    def __log(self, min_log_level, message):
        if min_log_level <= self.log_level:
            print(message)

    def send_agc(self):
        self.__log(LogLevel.Normal, "Sending AGC burst")
        self.wave_generator.one(self.leading_pulse_duration)
        self.wave_generator.zero(self.leading_gap_duration)

    def send_trailing_pulse(self):
        self.__log(LogLevel.Normal, "Sending trailing pulse")
        self.wave_generator.one(self.trailing_pulse_duration)
        if self.trailing_gap_duration > 0:
            self.wave_generator.zero(self.trailing_gap_duration)

    def process_code(self, ircode):
        if (self.leading_pulse_duration > 0) or (self.leading_gap_duration > 0):
            self.send_agc()
        self.__log(LogLevel.Normal, "Sending data")
        for i in ircode:
            if i == "0":
                self.zero()
            elif i == "1":
                self.one()
            else:
                self.__log(LogLevel.ErrorsOnly, "ERROR! Non-binary digit!")
                return 1
        if self.trailing_pulse_duration > 0:
            self.send_trailing_pulse()
        return 0

    def zero(self):
        self.__log(LogLevel.Verbose, "ZERO")
        self.wave_generator.one(self.zero_pulse_duration)
        self.wave_generator.zero(self.zero_gap_duration)

    def one(self):
        self.__log(LogLevel.Verbose, "ONE")
        self.wave_generator.one(self.one_pulse_duration)
        self.wave_generator.zero(self.one_gap_duration)


# RC-5 protocol class
class RC5:
    def __init__(
        self,
        master,
        log_level=LogLevel.Minimal,
        frequency=36000,
        duty_cycle=0.33,
        one_duration=889,
        zero_duration=889,
    ):
        self.master = master
        self.log_level = log_level
        self.wave_generator = Wave_generator(self)
        self.frequency = frequency
        self.duty_cycle = duty_cycle
        self.one_duration = one_duration
        self.zero_duration = zero_duration
        self.__log(LogLevel.Minimal, "RC-5 protocol initialized")

    def __log(self, min_log_level, message):
        if min_log_level <= self.log_level:
            print(message)

    def process_code(self, ircode):
        for i in ircode:
            if i == "0":
                self.zero()
            elif i == "1":
                self.one()
            else:
                self.__log(LogLevel.ErrorsOnly, "ERROR! Non-binary digit!")
                return 1
        return 0

    def zero(self):
        self.wave_generator.one(self.zero_duration)
        self.wave_generator.zero(self.zero_duration)

    def one(self):
        self.wave_generator.zero(self.one_duration)
        self.wave_generator.one(self.one_duration)


# RAW IR ones and zeroes
class RAW:
    def __init__(
        self,
        master,
        log_level=LogLevel.Minimal,
        frequency=36000,
        duty_cycle=0.33,
        one_duration=520,
        zero_duration=520,
    ):
        self.master = master
        self.log_level = log_level
        self.wave_generator = Wave_generator(self)
        self.frequency = frequency
        self.duty_cycle = duty_cycle
        self.one_duration = one_duration
        self.zero_duration = zero_duration

    def __log(self, min_log_level, message):
        if min_log_level <= self.log_level:
            print(message)

    def process_code(self, ircode):
        for i in ircode:
            if i == "0":
                self.zero()
            elif i == "1":
                self.one()
            else:
                self.__log(LogLevel.ErrorsOnly, "ERROR! Non-binary digit!")
                return 1
        return 0

    def zero(self):
        self.wave_generator.zero(self.zero_duration)

    def one(self):
        self.wave_generator.one(self.one_duration)


class IrSender:
    """Sends IR waveforms via local pigpiod (no root privileges required)."""

    def __init__(
        self,
        gpio_pin,
        protocol,
        protocol_config,
        log_level=LogLevel.Minimal,
        pigpio_host=None,
        pigpio_port=None,
    ):
        self.log_level = log_level
        self.gpio_pin = gpio_pin
        self.pigpio_host = pigpio_host or os.environ.get("PIGPIO_HOST", "localhost")
        self.pigpio_port = int(pigpio_port or os.environ.get("PIGPIO_PORT", "8888"))

        self.__log(LogLevel.Minimal, "Starting IR (via pigpiod)")
        self.__log(LogLevel.Normal, "Initializing protocol")
        if protocol == "NEC":
            self.protocol = NEC(self, log_level, **protocol_config)
        elif protocol == "RC-5":
            self.protocol = RC5(self, log_level, **protocol_config)
        elif protocol == "RAW":
            self.protocol = RAW(self, log_level, **protocol_config)
        else:
            self.__log(LogLevel.ErrorsOnly, "Protocol not specified! Exiting...")
            raise ValueError("Protocol not specified!")

        self.__log(LogLevel.Minimal, "IR ready")

    def __log(self, min_log_level, message):
        if min_log_level <= self.log_level:
            print(message)

    def send_code(self, ircode, nb=1):
        """Process and transmit the binary IR code via pigpiod using chunked wave_chain."""
        if nb < 1:
            return

        self.__log(
            LogLevel.Normal,
            f"Processing IR code: {' '.join([ircode[i:i+8] for i in range(0, len(ircode), 8)])}",
        )

        # Build a single packet's pulses; repeat `nb` times in DMA hardware via wave_chain
        # so we stay well within pigpiod's per-call socket limit and 12,000-pulse pool.
        self.protocol.wave_generator.pulses = []
        self.protocol.wave_generator.pulse_count = 0

        code = self.protocol.process_code(ircode)
        if code != 0:
            self.__log(LogLevel.ErrorsOnly, "Error in processing IR code!")
            raise RuntimeError("Error in processing IR code")

        pulses = self.protocol.wave_generator.pulses
        if not pulses:
            return

        pi = pigpio.pi(self.pigpio_host, self.pigpio_port)
        if not pi.connected:
            raise RuntimeError(
                f"Unable to connect to pigpiod at {self.pigpio_host}:{self.pigpio_port}. "
                "Ensure pigpiod service is running."
            )

        # Keep each wave_add_generic() socket payload well below pigpiod's ~65KB buffer
        chunk_size = 1500
        wave_ids = []
        try:
            pi.set_mode(self.gpio_pin, pigpio.OUTPUT)
            pi.wave_clear()

            for i in range(0, len(pulses), chunk_size):
                pi.wave_add_new()
                pi.wave_add_generic(pulses[i : i + chunk_size])
                wid = pi.wave_create()
                if wid < 0:
                    raise RuntimeError(f"Error creating pigpio wave chunk: {wid}")
                wave_ids.append(wid)

            if nb == 1:
                chain = list(wave_ids)
            else:
                chain = [255, 0, *wave_ids, 255, 1, nb & 0xFF, (nb >> 8) & 0xFF]

            self.__log(LogLevel.Normal, f"Sending wave chain ({len(wave_ids)} chunks x {nb})...")
            result = pi.wave_chain(chain)
            if result != 0:
                raise RuntimeError(f"Error sending pigpio wave chain: {result}")

            while pi.wave_tx_busy():
                time.sleep(0.05)
        finally:
            for wid in reversed(wave_ids):
                try:
                    pi.wave_delete(wid)
                except Exception:
                    pass
            try:
                pi.wave_clear()
            except Exception:
                pass
            pi.stop()

    def send_data(self, data, maxMask, mustInvert, nb=1):
        """Convert raw bytes into binary IR bits and transmit via pigpiod."""
        self.__log(LogLevel.Minimal, f"Sending {'inverted ' if mustInvert else ''}data:")
        self.__log(LogLevel.Minimal, (" ".join("{:x}".format(d) for d in data)).upper())

        code = []
        for i in range(len(data)):
            idx = i if mustInvert else (len(data) - i - 1)
            mask = 1
            while mask < maxMask and mask > 0:
                if mustInvert:
                    code.append("1" if data[idx] & mask else "0")
                else:
                    code.insert(0, "1" if data[idx] & mask else "0")
                mask <<= 1

        self.send_code("".join(code), nb)
