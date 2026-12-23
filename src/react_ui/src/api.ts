import axios, { AxiosError } from 'axios';
import { OperatingMode, FanSpeed, VerticalMode, HorizontalMode } from './constants';

/**
 * Interface for air pump settings
 */
export interface AirPumpSettings {
  temperature: number;
  fan_speed: FanSpeed;
  vertical_mode: VerticalMode;
  horizontal_mode: HorizontalMode;
}

/**
 * Interface for API responses
 */
export interface ApiResponse {
  status: string;
  message?: string;
  details?: Record<string, any>;
  [key: string]: any;
}

/**
 * Interface for room temperature response
 */
export interface RoomTemperatureResponse {
  temperature: number;
  unit: string;
  display_in_ui: boolean;
}

let unauthorizedHandler: (() => void) | null = null;

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

// Create axios instance with credentials and CSRF protection header
const axiosInstance = axios.create({
  baseURL: process.env.NODE_ENV === 'production' ? '' : 'https://localhost:8443',
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
    'X-Requested-With': 'fetch',
  },
});

axiosInstance.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    const reqUrl = error.config?.url || '';
    const isAuthMutation =
      reqUrl.startsWith('/auth/login') || reqUrl.startsWith('/auth/change_password');
    if (error.response?.status === 401 && !isAuthMutation && unauthorizedHandler) {
      unauthorizedHandler();
    }
    return Promise.reject(error);
  }
);

function formatAxiosError(error: unknown): Error {
  if (axios.isAxiosError(error)) {
    const data = error.response?.data as { detail?: string; message?: string } | undefined;
    const detail = data?.detail || data?.message;
    if (detail) {
      return new Error(detail);
    }
    if (error.response?.status) {
      return new Error(`Server responded with ${error.response.status}`);
    }
    return new Error(error.message || 'Network error');
  }
  return error instanceof Error ? error : new Error('Unknown error');
}

/**
 * API client for interacting with the Air Pump Control API
 */
const API = {
  getAuthStatus: async (): Promise<boolean> => {
    try {
      const response = await axiosInstance.get<ApiResponse>('/auth/status');
      return Boolean(response.data?.details?.authenticated);
    } catch (error) {
      throw formatAxiosError(error);
    }
  },

  login: async (password: string): Promise<ApiResponse> => {
    try {
      const response = await axiosInstance.post<ApiResponse>('/auth/login', { password });
      return response.data;
    } catch (error) {
      throw formatAxiosError(error);
    }
  },

  logout: async (): Promise<ApiResponse> => {
    try {
      const response = await axiosInstance.post<ApiResponse>('/auth/logout');
      return response.data;
    } catch (error) {
      throw formatAxiosError(error);
    }
  },

  changePassword: async (currentPassword: string, newPassword: string): Promise<ApiResponse> => {
    try {
      const response = await axiosInstance.post<ApiResponse>('/auth/change_password', {
        current_password: currentPassword,
        new_password: newPassword,
      });
      return response.data;
    } catch (error) {
      throw formatAxiosError(error);
    }
  },

  turnOff: async (): Promise<ApiResponse> => {
    try {
      const response = await axiosInstance.post<ApiResponse>('/air_pump/off/');
      return response.data;
    } catch (error) {
      throw formatAxiosError(error);
    }
  },

  sendCommand: async (mode: OperatingMode, settings: AirPumpSettings): Promise<ApiResponse> => {
    const endpoint = mode === 'heat' ? '/air_pump/heat/' : '/air_pump/cool/';
    try {
      const response = await axiosInstance.post<ApiResponse>(endpoint, settings);
      return response.data;
    } catch (error) {
      throw formatAxiosError(error);
    }
  },

  getState: async (): Promise<ApiResponse> => {
    try {
      const response = await axiosInstance.get<ApiResponse>('/air_pump/state/');
      return response.data;
    } catch (error) {
      throw formatAxiosError(error);
    }
  },

  getRoomTemperature: async (): Promise<ApiResponse> => {
    try {
      const response = await axiosInstance.get<ApiResponse>('/air_pump/room_temperature/');
      return response.data;
    } catch (error) {
      throw formatAxiosError(error);
    }
  },
};

export default API;
