import React, { useState, useEffect, useCallback } from "react";
import "./App.css";
import API, { AirPumpSettings, setUnauthorizedHandler } from "./api";
import {
  TEMPERATURE,
  MODES,
  FAN_SPEEDS,
  VERTICAL_MODES,
  HORIZONTAL_MODES,
  FanSpeed,
  VerticalMode,
  HorizontalMode,
  OperatingMode,
} from "./constants";
import {
  ModeSelector,
  DropdownSelect,
  TemperatureControl,
  Notification,
  LoginForm,
  ChangePasswordDialog,
  Option,
} from "./components";

interface NotificationState {
  message: string;
  type: "success" | "error" | "info";
}

const AirPumpControl: React.FC = () => {
  // Authentication state
  const [isAuthChecking, setIsAuthChecking] = useState<boolean>(true);
  const [isAuthenticated, setIsAuthenticated] = useState<boolean>(false);
  const [isLoggingIn, setIsLoggingIn] = useState<boolean>(false);
  const [loginError, setLoginError] = useState<string | null>(null);
  const [isPasswordDialogOpen, setIsPasswordDialogOpen] = useState<boolean>(false);

  // HVAC control state
  const [mode, setMode] = useState<OperatingMode>(MODES.HEAT);
  const [temperature, setTemperature] = useState<number>(TEMPERATURE.DEFAULT);
  const [fanSpeed, setFanSpeed] = useState<FanSpeed>(FAN_SPEEDS[0].value);
  const [verticalMode, setVerticalMode] = useState<VerticalMode>(VERTICAL_MODES[2].value);
  const [horizontalMode, setHorizontalMode] = useState<HorizontalMode>(HORIZONTAL_MODES[3].value);
  const [notification, setNotification] = useState<NotificationState | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [isStateLoading, setIsStateLoading] = useState<boolean>(false);
  const [roomTemperature, setRoomTemperature] = useState<number | null>(null);
  const [isTemperatureLoading, setIsTemperatureLoading] = useState<boolean>(false);
  const [shouldDisplayTemperature, setShouldDisplayTemperature] = useState<boolean>(true);

  const fanSpeedOptions = FAN_SPEEDS as readonly Option<FanSpeed>[];
  const verticalModeOptions = VERTICAL_MODES as readonly Option<VerticalMode>[];
  const horizontalModeOptions = HORIZONTAL_MODES as readonly Option<HorizontalMode>[];

  const showNotification = useCallback(
    (message: string, type: "success" | "error" | "info" = "info"): void => {
      setNotification({ message, type });
    },
    []
  );

  // Auto-dismiss notifications after 5 seconds
  useEffect(() => {
    if (!notification) return;
    const timer = setTimeout(() => setNotification(null), 5000);
    return () => clearTimeout(timer);
  }, [notification]);

  // Register global 401 handler
  useEffect(() => {
    setUnauthorizedHandler(() => {
      setIsAuthenticated(false);
      setIsPasswordDialogOpen(false);
      setLoginError("Your session has expired. Please sign in again.");
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  // Initial auth check
  useEffect(() => {
    const checkAuth = async () => {
      setIsAuthChecking(true);
      try {
        const authed = await API.getAuthStatus();
        setIsAuthenticated(authed);
      } catch (error) {
        setIsAuthenticated(false);
        setLoginError(
          error instanceof Error ? error.message : "Unable to reach controller"
        );
      } finally {
        setIsAuthChecking(false);
      }
    };
    checkAuth();
  }, []);

  const fetchCurrentState = useCallback(async (): Promise<void> => {
    setIsStateLoading(true);
    try {
      const response = await API.getState();

      if (response.status === "success" && response.details) {
        const state = response.details;
        if (state.mode) {
          setMode(state.power ? (state.mode as OperatingMode) : MODES.OFF);
        } else {
          setMode(MODES.OFF);
        }
        if (state.temperature) {
          setTemperature(state.temperature);
        }
        if (state.fan_speed) {
          setFanSpeed(state.fan_speed as FanSpeed);
        }
        if (state.vertical_mode) {
          setVerticalMode(state.vertical_mode as VerticalMode);
        }
        if (state.horizontal_mode) {
          setHorizontalMode(state.horizontal_mode as HorizontalMode);
        }
      }
    } catch (error) {
      showNotification(
        `Error fetching current state: ${error instanceof Error ? error.message : "Unknown error"}`,
        "error"
      );
    } finally {
      setIsStateLoading(false);
    }
  }, [showNotification]);

  const fetchRoomTemperature = useCallback(async (): Promise<void> => {
    setIsTemperatureLoading(true);
    try {
      const response = await API.getRoomTemperature();
      if (response.status === "success" && response.details) {
        if (response.details.temperature !== undefined && response.details.temperature !== null) {
          setRoomTemperature(response.details.temperature);
        } else {
          setRoomTemperature(null);
        }
        setShouldDisplayTemperature(!!response.details.display_in_ui);
      } else {
        setRoomTemperature(null);
        if (response.details?.display_in_ui !== undefined) {
          setShouldDisplayTemperature(!!response.details.display_in_ui);
        }
      }
    } catch (error) {
      console.error("Error fetching room temperature:", error);
      setRoomTemperature(null);
    } finally {
      setIsTemperatureLoading(false);
    }
  }, []);

  // Fetch state & temperature once authenticated
  useEffect(() => {
    if (!isAuthenticated) return;
    fetchCurrentState();
    fetchRoomTemperature();

    const temperatureInterval = setInterval(fetchRoomTemperature, 60000);
    return () => clearInterval(temperatureInterval);
  }, [isAuthenticated, fetchCurrentState, fetchRoomTemperature]);

  const handleLogin = async (password: string): Promise<void> => {
    setIsLoggingIn(true);
    setLoginError(null);
    try {
      await API.login(password);
      setIsAuthenticated(true);
    } catch (error) {
      setLoginError(error instanceof Error ? error.message : "Sign in failed");
    } finally {
      setIsLoggingIn(false);
    }
  };

  const handleLogout = async (): Promise<void> => {
    try {
      await API.logout();
    } catch (error) {
      console.error("Logout request failed:", error);
    } finally {
      setIsAuthenticated(false);
      setIsPasswordDialogOpen(false);
      setLoginError(null);
    }
  };

  const handleChangePassword = async (
    currentPassword: string,
    newPassword: string
  ): Promise<void> => {
    const response = await API.changePassword(currentPassword, newPassword);
    showNotification(response.message || "Password updated", "success");
  };

  const handleTemperatureIncrement = (): void => {
    setTemperature((prev) => Math.min(TEMPERATURE.MAX, prev + 1));
  };

  const handleTemperatureDecrement = (): void => {
    setTemperature((prev) => Math.max(TEMPERATURE.MIN, prev - 1));
  };

  const handleModeChange = (newMode: OperatingMode): void => {
    setMode(newMode);
  };

  const sendCommand = async (): Promise<void> => {
    setIsLoading(true);
    try {
      if (mode === MODES.OFF) {
        const response = await API.turnOff();
        showNotification(response.message || response.status, "success");
      } else {
        const settings: AirPumpSettings = {
          temperature,
          fan_speed: fanSpeed,
          vertical_mode: verticalMode,
          horizontal_mode: horizontalMode,
        };
        const response = await API.sendCommand(mode, settings);
        showNotification(`Command sent: ${response.message || response.status}`, "success");
      }
      await fetchCurrentState();
    } catch (error) {
      showNotification(
        `Error: ${error instanceof Error ? error.message : "Unknown error"}`,
        "error"
      );
    } finally {
      setIsLoading(false);
    }
  };

  if (isAuthChecking) {
    return (
      <div className="control-panel">
        <p>Checking session...</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    return (
      <LoginForm
        onLogin={handleLogin}
        isSubmitting={isLoggingIn}
        errorMessage={loginError}
      />
    );
  }

  if (isStateLoading) {
    return (
      <div className="control-panel">
        <p>Loading current state...</p>
      </div>
    );
  }

  return (
    <div className="container">
      <div className="control-panel">
        <div className="panel-header">
          <div className="brand-name">MITSUBISHI</div>
          <div className="header-actions">
            <button
              type="button"
              className="header-action-button"
              onClick={() => setIsPasswordDialogOpen(true)}
            >
              Password
            </button>
            <button
              type="button"
              className="header-action-button logout-button"
              onClick={handleLogout}
            >
              Log out
            </button>
          </div>
        </div>

        <TemperatureControl
          temperature={temperature}
          onIncrement={handleTemperatureIncrement}
          onDecrement={handleTemperatureDecrement}
        />

        <ModeSelector currentMode={mode} onSelectMode={handleModeChange} />

        <div className={`dropdowns ${mode === MODES.OFF ? "disabled" : ""}`}>
          <DropdownSelect<FanSpeed>
            id="fan-speed"
            label="Fan Speed"
            value={fanSpeed}
            options={fanSpeedOptions}
            onChange={setFanSpeed}
            disabled={mode === MODES.OFF}
          />

          <DropdownSelect<VerticalMode>
            id="vertical-mode"
            label="Vertical Mode"
            value={verticalMode}
            options={verticalModeOptions}
            onChange={setVerticalMode}
            disabled={mode === MODES.OFF}
          />

          <DropdownSelect<HorizontalMode>
            id="horizontal-mode"
            label="Horizontal Mode"
            value={horizontalMode}
            options={horizontalModeOptions}
            onChange={setHorizontalMode}
            disabled={mode === MODES.OFF}
          />

          {shouldDisplayTemperature && roomTemperature !== null && (
            <div className="room-temperature">
              <h3>Room Temperature</h3>
              {isTemperatureLoading ? (
                <p>Loading...</p>
              ) : (
                <p className="temperature">{roomTemperature}°C</p>
              )}
            </div>
          )}
        </div>

        <button
          type="button"
          onClick={sendCommand}
          className={`send-command-button ${isLoading ? "loading" : ""}`}
          disabled={isLoading}
        >
          {isLoading ? "Sending..." : mode === MODES.OFF ? "Turn Off" : "Send Command"}
        </button>

        <ChangePasswordDialog
          isOpen={isPasswordDialogOpen}
          onClose={() => setIsPasswordDialogOpen(false)}
          onSubmit={handleChangePassword}
        />

        <Notification
          message={notification?.message}
          type={notification?.type}
          onClose={() => setNotification(null)}
        />
      </div>
    </div>
  );
};

export default AirPumpControl;
