import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional

import yaml
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ir_sender.ir_sender import LogLevel
from ir_sender.mitsubishi import (
    AreaMode,
    ClimateMode,
    FanMode,
    ISeeMode,
    Mitsubishi,
    PowerfulMode,
    VanneHorizontalMode,
    VanneVerticalMode,
)
from security import (
    AuthContext,
    SESSION_COOKIE_NAME,
    SecurityManager,
)
from sensors.temperature_sensor import TemperatureSensor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("mitsubishi_ilp")


def load_config() -> Dict[str, Any]:
    """Load configuration from YAML file."""
    current_dir = os.path.dirname(__file__)
    default_path = os.path.join(current_dir, "..", "config.yaml")
    config_path = os.environ.get("CONFIG_PATH", default_path)

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception as exc:
        raise RuntimeError(f"Error loading configuration from {config_path}: {exc}") from exc


# Define enums for cleaner API interfaces
class FanSpeedEnum(str, Enum):
    LOW = "low"
    MED = "med"
    HIGH = "high"
    AUTO = "auto"


class VerticalModeEnum(str, Enum):
    AUTO = "auto"
    TOP = "top"
    MIDDLE_TOP = "middle_top"
    MIDDLE = "middle"
    MIDDLE_BOTTOM = "middle_bottom"
    BOTTOM = "bottom"
    SWING = "swing"


class HorizontalModeEnum(str, Enum):
    NOT_SET = "not_set"
    LEFT = "left"
    MIDDLE_LEFT = "middle_left"
    MIDDLE = "middle"
    MIDDLE_RIGHT = "middle_right"
    RIGHT = "right"
    SWING = "swing"


# Request and response models
class AirPumpRequest(BaseModel):
    temperature: int = Field(..., ge=16, le=31, description="Temperature setting (16-31°C)")
    fan_speed: FanSpeedEnum = Field(FanSpeedEnum.AUTO, description="Fan speed setting")
    vertical_mode: VerticalModeEnum = Field(VerticalModeEnum.MIDDLE, description="Vertical vane position")
    horizontal_mode: HorizontalModeEnum = Field(HorizontalModeEnum.MIDDLE, description="Horizontal vane position")


class LoginRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=1, max_length=128)


class AirPumpState(BaseModel):
    power: bool = Field(False, description="Power state (on/off)")
    mode: Optional[str] = Field(None, description="Current mode (cool/heat/off)")
    temperature: Optional[int] = Field(None, description="Temperature setting (16-31°C)")
    fan_speed: Optional[FanSpeedEnum] = Field(None, description="Fan speed setting")
    vertical_mode: Optional[VerticalModeEnum] = Field(None, description="Vertical vane position")
    horizontal_mode: Optional[HorizontalModeEnum] = Field(None, description="Horizontal vane position")
    last_updated: Optional[str] = Field(None, description="Last updated timestamp")


class ApiResponse(BaseModel):
    status: str
    message: Optional[str] = None
    details: Optional[Dict[str, Any]] = None


# Map enum values to IR sender constants
FAN_SPEED_MAP = {
    FanSpeedEnum.LOW: FanMode.Speed1,
    FanSpeedEnum.MED: FanMode.Speed2,
    FanSpeedEnum.HIGH: FanMode.Speed3,
    FanSpeedEnum.AUTO: FanMode.Auto,
}

VERTICAL_MODE_MAP = {
    VerticalModeEnum.AUTO: VanneVerticalMode.Auto,
    VerticalModeEnum.TOP: VanneVerticalMode.Top,
    VerticalModeEnum.MIDDLE_TOP: VanneVerticalMode.MiddleTop,
    VerticalModeEnum.MIDDLE: VanneVerticalMode.Middle,
    VerticalModeEnum.MIDDLE_BOTTOM: VanneVerticalMode.MiddleBottom,
    VerticalModeEnum.BOTTOM: VanneVerticalMode.Bottom,
    VerticalModeEnum.SWING: VanneVerticalMode.Swing,
}

HORIZONTAL_MODE_MAP = {
    HorizontalModeEnum.NOT_SET: VanneHorizontalMode.NotSet,
    HorizontalModeEnum.LEFT: VanneHorizontalMode.Left,
    HorizontalModeEnum.MIDDLE_LEFT: VanneHorizontalMode.MiddleLeft,
    HorizontalModeEnum.MIDDLE: VanneHorizontalMode.Middle,
    HorizontalModeEnum.MIDDLE_RIGHT: VanneHorizontalMode.MiddleRight,
    HorizontalModeEnum.RIGHT: VanneHorizontalMode.Right,
    HorizontalModeEnum.SWING: VanneHorizontalMode.Swing,
}


class AirPumpController:
    def __init__(self, gpio_pin: int, temperature_sensor: TemperatureSensor):
        self.gpio_pin = gpio_pin
        self.temperature_sensor = temperature_sensor
        self.controller = Mitsubishi(self.gpio_pin, LogLevel.ErrorsOnly)
        self._state = AirPumpState(last_updated=datetime.now(timezone.utc).isoformat())
        self._ir_lock = asyncio.Lock()

    async def turn_off(self) -> None:
        async with self._ir_lock:
            await asyncio.to_thread(self.controller.power_off)
            self._state.power = False
            self._state.mode = "off"
            self._state.last_updated = datetime.now(timezone.utc).isoformat()

    async def send_command(self, climate_mode, request: AirPumpRequest) -> None:
        async with self._ir_lock:
            await asyncio.to_thread(
                self.controller.send_command,
                climate_mode=climate_mode,
                temperature=request.temperature,
                fan_mode=FAN_SPEED_MAP[request.fan_speed],
                vanne_vertical_mode=VERTICAL_MODE_MAP[request.vertical_mode],
                vanne_horizontal_mode=HORIZONTAL_MODE_MAP[request.horizontal_mode],
                isee_mode=ISeeMode.ISeeOff,
                area_mode=AreaMode.Full,
                powerful=PowerfulMode.PowerfulOff,
            )
            self._state.power = True
            self._state.mode = "cool" if climate_mode == ClimateMode.Cold else "heat"
            self._state.temperature = request.temperature
            self._state.fan_speed = request.fan_speed
            self._state.vertical_mode = request.vertical_mode
            self._state.horizontal_mode = request.horizontal_mode
            self._state.last_updated = datetime.now(timezone.utc).isoformat()

    def get_state(self) -> AirPumpState:
        return self._state

    def get_room_temperature(self) -> Optional[float]:
        return self.temperature_sensor.read_temperature()


def create_app(
    config_override: Optional[Dict[str, Any]] = None,
    security_override: Optional[SecurityManager] = None,
    controller_override: Optional[AirPumpController] = None,
) -> FastAPI:
    cfg = config_override if config_override is not None else load_config()
    debug = bool(cfg.get("debug", False))

    temp_sensor_cfg = cfg.get("temperature_sensor", {}) or {}
    temp_sensor = TemperatureSensor(
        device_path=temp_sensor_cfg.get("device_path", "/sys/bus/w1/devices/28-00000a91e6ad"),
        enabled=bool(temp_sensor_cfg.get("enabled", True)),
        refresh_interval=int(temp_sensor_cfg.get("refresh_interval", 60)),
    )
    temp_display_in_ui = bool(temp_sensor_cfg.get("display_in_ui", True))

    security_mgr = security_override if security_override is not None else SecurityManager.from_config(cfg)
    controller_instance = controller_override

    def get_controller() -> AirPumpController:
        nonlocal controller_instance
        if controller_instance is None:
            gpio_pin = int(cfg["gpio"]["pin"])
            controller_instance = AirPumpController(gpio_pin, temp_sensor)
        return controller_instance

    def require_auth(request: Request) -> AuthContext:
        return security_mgr.require_auth(request)

    def require_ui_session(request: Request) -> AuthContext:
        return security_mgr.require_ui_session(request)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logger.info("Starting Mitsubishi ILP IR Control API (v2.0.0)...")
        yield
        logger.info("Shutting down Mitsubishi ILP IR Control API...")

    application = FastAPI(
        title="Mitsubishi ILP IR Control API",
        description="Control your Mitsubishi HVAC system via IR signals",
        version="2.0.0",
        lifespan=lifespan,
        docs_url="/docs" if debug else None,
        redoc_url="/redoc" if debug else None,
        openapi_url="/openapi.json" if debug else None,
    )

    # Configure CORS only when explicitly enabled (same-origin /ui does not need CORS)
    cors_cfg = cfg.get("cors", {}) or {}
    if cors_cfg.get("enabled", False):
        allow_origins = list(cors_cfg.get("allow_origins", []))
        allow_origin_regex = cors_cfg.get("allow_origin_regex", None)
        if "*" in allow_origins:
            raise RuntimeError("Wildcard CORS origin '*' is not permitted with credentials enabled")
        application.add_middleware(
            CORSMiddleware,
            allow_origins=allow_origins,
            allow_origin_regex=allow_origin_regex,
            allow_methods=cors_cfg.get("allow_methods", ["GET", "POST"]),
            allow_headers=cors_cfg.get(
                "allow_headers", ["Authorization", "Content-Type", "X-Requested-With"]
            ),
            allow_credentials=True,
        )

    @application.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith(("/air_pump/", "/auth/")):
            response.headers["Cache-Control"] = "no-store"
        if request.url.scheme == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    # Mount the React UI if enabled and build folder exists
    ui_cfg = cfg.get("ui", {}) or {}
    ui_enabled = bool(ui_cfg.get("enabled", True))
    ui_build_dir = os.path.join(os.path.dirname(__file__), "react_ui", "build")
    if ui_enabled and os.path.isdir(ui_build_dir):
        application.mount("/ui", StaticFiles(directory=ui_build_dir, html=True), name="static")

    # General endpoints
    @application.get("/", response_model=ApiResponse, tags=["General"])
    async def read_root():
        return ApiResponse(
            status="success",
            message="Mitsubishi ILP IR Control API",
            details={"ui_url": "/ui"} if ui_enabled else None,
        )

    @application.get("/health", response_model=ApiResponse, tags=["General"])
    async def health_check():
        return ApiResponse(status="healthy")

    # Authentication endpoints (for React UI)
    @application.get("/auth/status", response_model=ApiResponse, tags=["Authentication"])
    async def auth_status(request: Request):
        ctx = security_mgr.get_session_context(request)
        return ApiResponse(
            status="success",
            details={"authenticated": ctx is not None},
        )

    @application.post("/auth/login", response_model=ApiResponse, tags=["Authentication"])
    async def auth_login(payload: LoginRequest, request: Request, response: Response):
        security_mgr._enforce_csrf_header(request)
        token = security_mgr.authenticate_login(request, payload.password)
        security_mgr.set_session_cookie(response, token)
        return ApiResponse(status="success", message="Authenticated")

    @application.post("/auth/logout", response_model=ApiResponse, tags=["Authentication"])
    async def auth_logout(request: Request, response: Response):
        security_mgr._enforce_csrf_header(request)
        security_mgr.revoke_session_token(request.cookies.get(SESSION_COOKIE_NAME))
        security_mgr.clear_session_cookie(response)
        return ApiResponse(status="success", message="Logged out")

    @application.post("/auth/change_password", response_model=ApiResponse, tags=["Authentication"])
    async def auth_change_password(
        payload: ChangePasswordRequest,
        request: Request,
        response: Response,
        _ctx: AuthContext = Depends(require_ui_session),
    ):
        new_token = await security_mgr.change_password(
            request, payload.current_password, payload.new_password
        )
        security_mgr.set_session_cookie(response, new_token)
        return ApiResponse(
            status="success",
            message="Password updated. All other sessions have been signed out.",
        )

    # Protected Air Pump Control endpoints (Bearer token OR UI session cookie)
    @application.post("/air_pump/off/", response_model=ApiResponse, tags=["Air Pump Control"])
    async def turn_off_air_pump(
        _auth: AuthContext = Depends(require_auth),
        controller: AirPumpController = Depends(get_controller),
    ):
        try:
            await controller.turn_off()
            return ApiResponse(status="success", message="Air pump turned off")
        except Exception:
            logger.exception("Failed to turn off air pump")
            raise HTTPException(status_code=500, detail="Failed to turn off air pump")

    @application.post("/air_pump/cool/", response_model=ApiResponse, tags=["Air Pump Control"])
    async def cool_air_pump(
        request_body: AirPumpRequest,
        _auth: AuthContext = Depends(require_auth),
        controller: AirPumpController = Depends(get_controller),
    ):
        try:
            await controller.send_command(ClimateMode.Cold, request_body)
            return ApiResponse(
                status="success",
                message="Cooling command sent",
                details={"mode": "cool", "settings": request_body.model_dump()},
            )
        except Exception:
            logger.exception("Failed to send cooling command")
            raise HTTPException(status_code=500, detail="Failed to send cooling command")

    @application.post("/air_pump/heat/", response_model=ApiResponse, tags=["Air Pump Control"])
    async def heat_air_pump(
        request_body: AirPumpRequest,
        _auth: AuthContext = Depends(require_auth),
        controller: AirPumpController = Depends(get_controller),
    ):
        try:
            await controller.send_command(ClimateMode.Hot, request_body)
            return ApiResponse(
                status="success",
                message="Heating command sent",
                details={"mode": "heat", "settings": request_body.model_dump()},
            )
        except Exception:
            logger.exception("Failed to send heating command")
            raise HTTPException(status_code=500, detail="Failed to send heating command")

    @application.get("/air_pump/state/", response_model=ApiResponse, tags=["Air Pump Control"])
    async def get_air_pump_state(
        _auth: AuthContext = Depends(require_auth),
        controller: AirPumpController = Depends(get_controller),
    ):
        try:
            state = controller.get_state()
            return ApiResponse(
                status="success",
                message="Current air pump state retrieved",
                details=state.model_dump(),
            )
        except Exception:
            logger.exception("Failed to get air pump state")
            raise HTTPException(status_code=500, detail="Failed to get air pump state")

    @application.get(
        "/air_pump/room_temperature/", response_model=ApiResponse, tags=["Air Pump Monitoring"]
    )
    async def get_room_temperature(
        _auth: AuthContext = Depends(require_auth),
        controller: AirPumpController = Depends(get_controller),
    ):
        try:
            temp = controller.get_room_temperature()
            if temp is None:
                return ApiResponse(
                    status="error",
                    message="Temperature sensor reading failed",
                    details={
                        "enabled": temp_sensor.enabled,
                        "display_in_ui": temp_display_in_ui,
                    },
                )
            return ApiResponse(
                status="success",
                message="Room temperature retrieved",
                details={
                    "temperature": round(temp, 1),
                    "unit": "celsius",
                    "display_in_ui": temp_display_in_ui,
                },
            )
        except Exception:
            logger.exception("Failed to get room temperature")
            raise HTTPException(status_code=500, detail="Failed to get room temperature")

    @application.exception_handler(Exception)
    async def general_exception_handler(request: Request, exc: Exception):
        logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"status": "error", "message": "Internal server error"},
        )

    return application


if os.environ.get("MITSUBISHI_ILP_SKIP_AUTO_APP") != "1":
    app = create_app()
else:
    app = None


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=8443)
