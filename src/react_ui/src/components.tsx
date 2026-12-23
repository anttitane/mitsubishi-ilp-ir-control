import React, { useEffect, useRef, useState } from "react";
import { OperatingMode } from "./constants";

/**
 * Interface for ModeSelector props
 */
interface ModeSelectorProps {
  currentMode: OperatingMode;
  onSelectMode: (mode: OperatingMode) => void;
}

/**
 * ModeSelector - Component for selecting the air pump operation mode
 */
export function ModeSelector({ currentMode, onSelectMode }: ModeSelectorProps): React.ReactElement {
  const modes = [
    { value: "heat" as OperatingMode, label: "Heat" },
    { value: "cool" as OperatingMode, label: "Cool" },
    { value: "off" as OperatingMode, label: "Off" }
  ];

  return (
    <div className="mode-buttons">
      {modes.map(mode => (
        <button
          type="button"
          key={mode.value}
          className={currentMode === mode.value ? "active" : ""}
          onClick={() => onSelectMode(mode.value)}
        >
          {mode.label}
        </button>
      ))}
    </div>
  );
}

/**
 * Option interface for dropdown options
 */
export interface Option<T> {
  value: T;
  label: string;
}

/**
 * Interface for DropdownSelect props
 */
interface DropdownSelectProps<T> {
  id: string;
  label: string;
  value: T;
  options: readonly Option<T>[] | Option<T>[];
  onChange: (value: T) => void;
  disabled?: boolean;
}

/**
 * DropdownSelect - Reusable dropdown component
 */
export function DropdownSelect<T extends string>({
  id,
  label,
  value,
  options,
  onChange,
  disabled
}: DropdownSelectProps<T>): React.ReactElement {
  return (
    <div className="dropdown-item">
      <label htmlFor={id}>{label}:</label>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value as T)}
        disabled={disabled}
      >
        {options.map(option => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  );
}

/**
 * Interface for TemperatureControl props
 */
interface TemperatureControlProps {
  temperature: number;
  onIncrement: () => void;
  onDecrement: () => void;
}

/**
 * TemperatureControl - Component for displaying and controlling temperature
 */
export function TemperatureControl({
  temperature,
  onIncrement,
  onDecrement
}: TemperatureControlProps): React.ReactElement {
  return (
    <div className="temperature-control">
      <div className="temperature">{temperature}°C</div>
      <div className="temperature-buttons">
        <button type="button" onClick={onDecrement} aria-label="Decrease temperature">-</button>
        <button type="button" onClick={onIncrement} aria-label="Increase temperature">+</button>
      </div>
    </div>
  );
}

/**
 * Interface for Notification props
 */
interface NotificationProps {
  message?: string;
  type?: "success" | "error" | "info";
  onClose?: () => void;
}

/**
 * Notification - Component for displaying feedback messages
 */
export function Notification({
  message,
  type = "info",
  onClose
}: NotificationProps): React.ReactElement | null {
  if (!message) return null;

  return (
    <div className={`notification ${type}`} role="status">
      <span>{message}</span>
      {onClose && (
        <button type="button" className="close-button" onClick={onClose} aria-label="Dismiss">
          ×
        </button>
      )}
    </div>
  );
}

interface LoginFormProps {
  onLogin: (password: string) => Promise<void>;
  isSubmitting: boolean;
  errorMessage: string | null;
}

/**
 * LoginForm - Accessible sign-in form with autofill support and show-password toggle
 */
export function LoginForm({
  onLogin,
  isSubmitting,
  errorMessage,
}: LoginFormProps): React.ReactElement {
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password) return;
    await onLogin(password);
    setPassword("");
  };

  return (
    <div className="container">
      <div className="control-panel auth-panel">
        <div className="panel-header">
          <div className="brand-name">MITSUBISHI</div>
        </div>
        <h1 className="auth-title">Sign In</h1>
        <form onSubmit={handleSubmit} className="auth-form">
          <input
            type="text"
            name="username"
            autoComplete="username"
            value="admin"
            readOnly
            tabIndex={-1}
            className="visually-hidden"
            aria-hidden="true"
          />
          <div className="form-field">
            <label htmlFor="login-password">Password</label>
            <div className="password-input-row">
              <input
                id="login-password"
                name="password"
                type={showPassword ? "text" : "password"}
                autoComplete="current-password"
                enterKeyHint="done"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                autoFocus
                disabled={isSubmitting}
              />
              <button
                type="button"
                className="toggle-password-button"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-pressed={showPassword}
              >
                {showPassword ? "Hide" : "Show"}
              </button>
            </div>
          </div>

          {errorMessage && (
            <p className="form-error" role="alert">
              {errorMessage}
            </p>
          )}

          <button
            type="submit"
            className={`send-command-button auth-submit-button ${isSubmitting ? "loading" : ""}`}
            disabled={isSubmitting || !password}
          >
            {isSubmitting ? "Signing In..." : "Sign In"}
          </button>
        </form>
      </div>
    </div>
  );
}

interface ChangePasswordDialogProps {
  isOpen: boolean;
  onClose: () => void;
  onSubmit: (currentPassword: string, newPassword: string) => Promise<void>;
}

/**
 * ChangePasswordDialog - Native <dialog> modal for changing the UI password
 */
export function ChangePasswordDialog({
  isOpen,
  onClose,
  onSubmit,
}: ChangePasswordDialogProps): React.ReactElement {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPasswords, setShowPasswords] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (isOpen && !dialog.open) {
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setShowPasswords(false);
      setErrorMessage(null);
      dialog.showModal();
    } else if (!isOpen && dialog.open) {
      dialog.close();
    }
  }, [isOpen]);

  const handleClose = () => {
    const dialog = dialogRef.current;
    if (dialog) {
      dialog.returnValue = "";
    }
    setCurrentPassword("");
    setNewPassword("");
    setConfirmPassword("");
    setErrorMessage(null);
    onClose();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMessage(null);

    if (newPassword.length < 12) {
      setErrorMessage("New password must be at least 12 characters long.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setErrorMessage("New passwords do not match.");
      return;
    }
    if (currentPassword === newPassword) {
      setErrorMessage("New password must differ from current password.");
      return;
    }

    setIsSubmitting(true);
    try {
      await onSubmit(currentPassword, newPassword);
      handleClose();
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "Failed to change password");
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      className="password-dialog"
      aria-labelledby="change-password-title"
      onClose={handleClose}
    >
      <h1 id="change-password-title" className="dialog-title">
        Change Password
      </h1>
      <p className="dialog-hint">
        Minimum 12 characters. Changing your password signs out other browser sessions without affecting Home Assistant.
      </p>
      <form onSubmit={handleSubmit} className="auth-form">
        <input
          type="text"
          name="username"
          autoComplete="username"
          value="admin"
          readOnly
          tabIndex={-1}
          className="visually-hidden"
          aria-hidden="true"
        />

        <div className="form-field">
          <label htmlFor="current-password">Current Password</label>
          <input
            id="current-password"
            name="current-password"
            type={showPasswords ? "text" : "password"}
            autoComplete="current-password"
            enterKeyHint="next"
            value={currentPassword}
            onChange={(e) => setCurrentPassword(e.target.value)}
            required
            autoFocus
            disabled={isSubmitting}
          />
        </div>

        <div className="form-field">
          <label htmlFor="new-password">New Password</label>
          <input
            id="new-password"
            name="new-password"
            type={showPasswords ? "text" : "password"}
            autoComplete="new-password"
            enterKeyHint="next"
            minLength={12}
            maxLength={128}
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            required
            disabled={isSubmitting}
          />
        </div>

        <div className="form-field">
          <label htmlFor="confirm-password">Confirm New Password</label>
          <input
            id="confirm-password"
            name="confirm-password"
            type={showPasswords ? "text" : "password"}
            autoComplete="new-password"
            enterKeyHint="done"
            minLength={12}
            maxLength={128}
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            required
            disabled={isSubmitting}
          />
        </div>

        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={showPasswords}
            onChange={(e) => setShowPasswords(e.target.checked)}
          />
          <span>Show passwords</span>
        </label>

        {errorMessage && (
          <p className="form-error" role="alert">
            {errorMessage}
          </p>
        )}

        <div className="dialog-actions">
          <button
            type="button"
            className="secondary-button"
            onClick={handleClose}
            disabled={isSubmitting}
          >
            Cancel
          </button>
          <button
            type="submit"
            className="send-command-button"
            disabled={isSubmitting}
          >
            {isSubmitting ? "Updating..." : "Update Password"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
