# Mitsubishi ILP IR Control

A FastAPI-based server and React web interface for controlling Mitsubishi air-to-air heat pumps (ILP / HVAC) via infrared (IR) signals from a Raspberry Pi GPIO pin, with optional DS1820 1-wire room temperature sensing.

Designed for secure local-network deployment on low-power boards such as the **Raspberry Pi Zero W**: native HTTPS (TLS 1.2+), separate Home Assistant Bearer token and browser session authentication, and non-root execution via localhost-only `pigpiod`.

<img src="./img/ui.jpg" alt="Mitsubishi ILP Web UI" width="300">

---

## Documentation Index

This README is structured following the [Diátaxis](https://diataxis.fr/) framework so you can jump straight to what you need:

- **[Tutorial: Getting Started](#tutorial-getting-started)** — Step-by-step installation from a fresh Raspberry Pi OS to a running HTTPS controller.
- **[How-To Guides](#how-to-guides)** — Day-to-day tasks (rotating tokens, resetting passwords, configuring firewall, optional Wi-Fi & CORS tweaks).
- **[Reference](#reference)** — Configuration file schema, environment secrets, HTTP API endpoints, and available HVAC values.
- **[Explanation](#explanation)** — Security architecture, why `pigpiod -l` is used instead of running as `root`, and how authentication & sessions work.

---

## Tutorial: Getting Started

Follow this tutorial to install and run the controller securely on a Raspberry Pi.

### Prerequisites

**Hardware:**
- Raspberry Pi (tested on **Raspberry Pi Zero W**; works on other Raspberry Pi models)
- IR LED transmitter circuit connected to a GPIO pin (for example, see [this Raspberry Pi IR remote guide](https://www.raspberry-pi-geek.com/Archive/2015/10/Raspberry-Pi-IR-remote))
- Mitsubishi HVAC unit
- DS1820 1-wire temperature sensor *(optional)*

**Software:**
- Raspberry Pi OS (Bookworm or Bullseye)
- Python 3.9+

> **Tip for isolated/offline networks:** Complete Steps 1–6 while your Raspberry Pi has internet access so `apt` and `pip` can download packages. You can generate the TLS certificate for the Pi's future static IP ahead of time, then move the Pi to an isolated network afterward.

### 1. Install system packages

```sh
sudo apt update && sudo apt upgrade -y
sudo apt install -y git python3 python3-venv python3-pip pigpio openssl ufw
```

### 2. Enable 1-wire at boot (optional, for DS1820 sensor)

Loading the 1-wire overlay at boot removes any need for root `modprobe` calls at runtime:

```sh
BOOT_CFG=$([ -f /boot/firmware/config.txt ] && echo /boot/firmware/config.txt || echo /boot/config.txt)
grep -q "^dtoverlay=w1-gpio" "$BOOT_CFG" || echo "dtoverlay=w1-gpio" | sudo tee -a "$BOOT_CFG"
```

*(Reboot after setup if you just enabled 1-wire for the first time.)*

### 3. Clone the repository and install Python dependencies

```sh
git clone https://github.com/anttitane/mitsubishi-ilp-ir-control.git
cd mitsubishi-ilp-ir-control/src
python3 -m venv venv
./venv/bin/pip install --upgrade pip
./venv/bin/pip install -r requirements.txt
cd ..
```

### 4. Configure your GPIO pin and sensor

Edit `config.yaml` and set your IR transmitter GPIO pin (and 1-wire device path if using a DS1820 sensor):

```sh
nano config.yaml
```

### 5. Create a dedicated non-root user and enable localhost-only `pigpiod`

```sh
sudo useradd --system --no-create-home --shell /usr/sbin/nologin ilp
sudo mkdir -p /etc/systemd/system/pigpiod.service.d
sudo cp deploy/pigpiod-override.conf /etc/systemd/system/pigpiod.service.d/override.conf
sudo systemctl daemon-reload
sudo systemctl enable --now pigpiod
```

Confirm `pigpiod` is bound strictly to loopback (`[::1]:8888` or `127.0.0.1:8888`):

```sh
sudo ss -tlnp | grep 8888
```

### 6. Generate TLS certificates and authentication credentials

Generate a private local Root CA (valid 50 years by default) and server certificate (valid 825 days for Safari/iOS compatibility) using your Pi's static IP address and hostname:

```sh
sudo ./scripts/generate_certs.sh <RASPBERRY_PI_IP> <PI_HOSTNAME> /etc/mitsubishi-ilp/tls
```
*(When renewing `server.crt` later, re-running this script reuses the existing `ca.crt` so Home Assistant and trusted browsers require no reconfiguration.)*

Provision the API Bearer token, session signing key, and initial Web UI admin password:

```sh
sudo ./scripts/setup_auth.py
```

Save the two values you will need for clients:
- **`API_TOKEN`** printed by `setup_auth.py` (for Home Assistant or API clients).
- **`/etc/mitsubishi-ilp/tls/ca.crt`** (public CA certificate to verify HTTPS in Home Assistant or your browser; never share `ca.key`).

### 7. Install and start the systemd service

*(If you cloned the repository somewhere other than `/home/pi/mitsubishi-ilp-ir-control`, update the paths in `deploy/mitsubishi-ilp.service` first.)*

```sh
# Allow the unprivileged 'ilp' user to traverse your home directory (required on Bookworm where ~ is 0700)
chmod o+x "$HOME"

sudo cp deploy/mitsubishi-ilp.service /etc/systemd/system/mitsubishi-ilp.service
sudo systemctl daemon-reload
sudo systemctl enable --now mitsubishi-ilp.service
sudo systemctl status mitsubishi-ilp.service
```

### 8. Verify it works

- Open `https://<RASPBERRY_PI_IP>:8443/ui/` in a browser and sign in with the password you set in Step 6.
- Or test via `curl` from another machine:

```sh
curl --cacert ca.crt \
  -H "Authorization: Bearer <API_TOKEN>" \
  https://<RASPBERRY_PI_IP>:8443/air_pump/state/
```

---

## How-To Guides

### Change or reset the Web UI password

- **From the Web UI:** Sign in at `https://<RASPBERRY_PI_IP>:8443/ui/`, click **Password** in the header, and enter your current and new password (minimum 12 characters). All other active browser sessions are immediately signed out; Home Assistant continues working uninterrupted.
- **From the Raspberry Pi CLI (recovery):**
  ```sh
  sudo ./scripts/setup_auth.py --reset-password
  ```

### Rotate the Home Assistant API token

```sh
sudo ./scripts/setup_auth.py --rotate-api-token
sudo systemctl restart mitsubishi-ilp.service
```

Then update the token in Home Assistant via **Settings → Devices & Services → Mitsubishi ILP IR Control → Reconfigure**.

### Restrict network access with `ufw`

Allow HTTPS (`8443/tcp`) and SSH (`22/tcp`) only from trusted hosts or your local management subnet:

```sh
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow from <TRUSTED_SUBNET_CIDR> to any port 22 proto tcp
sudo ufw allow from <TRUSTED_SUBNET_CIDR> to any port 8443 proto tcp
sudo ufw enable
```

### Disable Wi-Fi power saving (recommended on Pi Zero W)

Prevents the Pi from dropping off Wi-Fi during idle periods:

```sh
sudo tee /etc/NetworkManager/conf.d/wifi-powersave-off.conf >/dev/null <<'EOF'
[connection]
wifi.powersave = 2
EOF
sudo systemctl restart NetworkManager
iw dev wlan0 get power_save   # Expected: Power save: off
```

### Rebuilding the React Web UI (development)

Pre-built static assets are committed in `src/react_ui/build/` so Raspberry Pi Zero W boards do not need Node.js or Webpack installed. If you modify the frontend on a development machine:

```sh
cd src/react_ui
npm install --legacy-peer-deps
npm run build
```

### Running the automated test suite

```sh
python3 -m unittest discover -s tests -v
```

---

## Reference

### Configuration (`config.yaml`)

| Key | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `debug` | `bool` | `false` | Enables Swagger `/docs`, `/redoc`, and `/openapi.json` when `true`. Keep `false` in production. |
| `gpio.pin` | `int` | `23` | BCM GPIO pin connected to the IR transmitter. |
| `temperature_sensor.enabled` | `bool` | `true` | Enable/disable DS1820 1-wire sensor polling. |
| `temperature_sensor.device_path` | `string` | `/sys/bus/w1/devices/...` | Path to your 1-wire device directory containing `w1_slave`. |
| `temperature_sensor.refresh_interval` | `int` | `60` | Cache duration in seconds (`0` reads on every request). |
| `temperature_sensor.display_in_ui` | `bool` | `true` | Show room temperature in the React Web UI. |
| `ui.enabled` | `bool` | `true` | Mount the React Web UI at `/ui`. Set `false` for API-only deployments. |
| `auth.ui_auth_file` | `string` | `/var/lib/mitsubishi-ilp/ui_auth.json` | Path to writable JSON file storing the UI password hash and version. |
| `auth.session_ttl_seconds` | `int` | `86400` | Browser session cookie lifetime in seconds (24 hours). |
| `auth.cookie_secure` | `bool` | `true` | Marks the session cookie `Secure` (HTTPS only). |
| `auth.rate_limit_max_failures` | `int` | `5` | Failed auth attempts per IP before returning `429 Too Many Requests`. |
| `auth.rate_limit_window_seconds` | `int` | `600` | Sliding window in seconds for rate-limit tracking. |
| `cors.enabled` | `bool` | `false` | Disabled by default because `/ui` is same-origin. Wildcard `*` is forbidden when enabled. |

### Secrets & Environment Files

| File | Permissions | Owner | Purpose |
| :--- | :--- | :--- | :--- |
| `/etc/mitsubishi-ilp/secrets.env` | `0640` | `root:ilp` | Read-only to the service; holds `API_TOKEN` and `SESSION_SECRET`. |
| `/var/lib/mitsubishi-ilp/ui_auth.json` | `0600` | `ilp:ilp` | Writable by the service; holds `password_hash` (`scrypt`) and `password_version`. |
| `/etc/mitsubishi-ilp/tls/ca.key` | `0600` | `root:root` | Private Root CA key (never readable by the web service). |
| `/etc/mitsubishi-ilp/tls/server.key` | `0640` | `root:ilp` | Server TLS private key used by Uvicorn. |

### HTTP API Endpoints

All `/air_pump/*` endpoints require either `Authorization: Bearer <API_TOKEN>` **or** a valid `ilp_session` cookie (plus `X-Requested-With: fetch` on `POST` requests).

| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | Liveness check (`{"status": "healthy"}`). |
| `GET` | `/auth/status` | Public | Returns `{"authenticated": true\|false}` for the current browser session. |
| `POST` | `/auth/login` | CSRF header | Body: `{"password": "..."}`. Sets `ilp_session` cookie on success. |
| `POST` | `/auth/logout` | CSRF header | Revokes and clears the active browser session cookie. |
| `POST` | `/auth/change_password` | UI cookie + CSRF | Body: `{"current_password": "...", "new_password": "..."}`. Rejects Bearer-only tokens (`403`). |
| `POST` | `/air_pump/heat/` | Bearer or UI cookie | Send heating IR command (`AirPumpRequest` JSON body). |
| `POST` | `/air_pump/cool/` | Bearer or UI cookie | Send cooling IR command (`AirPumpRequest` JSON body). |
| `POST` | `/air_pump/off/` | Bearer or UI cookie | Power off the HVAC unit. |
| `GET` | `/air_pump/state/` | Bearer or UI cookie | Return last commanded HVAC state. |
| `GET` | `/air_pump/room_temperature/` | Bearer or UI cookie | Read DS1820 room temperature in Celsius. |

### Request Body (`AirPumpRequest`) & Allowed Values

```json
{
  "temperature": 22,
  "fan_speed": "high",
  "vertical_mode": "middle_top",
  "horizontal_mode": "middle_right"
}
```

- **`temperature`**: integer `16`–`31` (°C)
- **`fan_speed`**: `auto`, `low`, `med`, `high`
- **`vertical_mode`**: `auto`, `top`, `middle_top`, `middle`, `middle_bottom`, `bottom`, `swing`
- **`horizontal_mode`**: `not_set`, `left`, `middle_left`, `middle`, `middle_right`, `right`, `swing`

---

## Explanation

### Security Architecture

```text
Home Assistant  ──HTTPS :8443 (CA-verified, Bearer token)──▶  Uvicorn + FastAPI (user: ilp)
Browser (/ui)   ──HTTPS :8443 (HttpOnly/SameSite cookie)───▶    ├── localhost:8888 ──▶ pigpiod -l (GPIO IR)
                                                                ├── Read-only  ──▶ /sys/bus/w1/... (DS1820)
                                                                ├── Read-only  ──▶ /etc/mitsubishi-ilp/secrets.env
                                                                └── Read-write ──▶ /var/lib/mitsubishi-ilp/ui_auth.json
```

- **Why no default password?** Shipping a hardcoded default password creates a common vulnerability if left unchanged. Instead, the server fails closed on startup until `scripts/setup_auth.py` creates `secrets.env` and `ui_auth.json`.
- **Why two separate credentials (`API_TOKEN` vs. UI password)?** Home Assistant authenticates machine-to-machine with a long-lived Bearer token, while browsers use an `HttpOnly; Secure; SameSite=Strict` HMAC-signed cookie (`password_version.session_id.expires.signature`). Changing the UI password increments `password_version`, immediately invalidating all other browser sessions without breaking Home Assistant automations.
- **Why `hashlib.scrypt`?** It is memory-hard and ships in Python's standard library OpenSSL bindings — avoiding slow or fragile C-extension wheel builds on ARMv6 (Raspberry Pi Zero W).
- **Why `pigpiod -l` instead of direct `libpigpio.so`?** Loading `libpigpio.so` directly via `ctypes` requires `/dev/mem` (`root`) access inside the web server process. Delegating waveform transmission to `pigpiod -l` (bound strictly to loopback `localhost:8888`, using chunked `wave_chain` DMA loops) lets FastAPI/Uvicorn run as an unprivileged `ilp` user with `ProtectSystem=strict` and `NoNewPrivileges=yes`.
- **Credits:** The Mitsubishi IR waveform encoding in `src/ir_sender/` is adapted from [Ericmas001/HVAC-IR-Control](https://github.com/Ericmas001/HVAC-IR-Control).

## Home Assistant Integration

Pair this server with the companion custom integration:
**[mitsubishi-ilp-ir-control-ha-integration](https://github.com/anttitane/mitsubishi-ilp-ir-control-ha-integration)**

## License

MIT — see [LICENSE](LICENSE).
