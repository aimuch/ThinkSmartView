// 几页共用的数据：React Query 按页面需要定时刷新，切页不重取（同一份缓存）
import { useQuery } from "@tanstack/react-query"
import { api, type DeviceHealthData, type DevicesData, type StatusData } from "@/lib/api"

export const useStatus = () =>
  useQuery({ queryKey: ["status"], queryFn: () => api<StatusData>("status"), refetchInterval: 30_000 })

// 设备在线状态：5 秒一次（设备待机时每 10 秒一次心跳）
export const useDevices = () =>
  useQuery({ queryKey: ["devices"], queryFn: () => api<DevicesData>("devices"), refetchInterval: 5_000 })

export const useDeviceHealth = () =>
  useQuery({ queryKey: ["device-health"], queryFn: () => api<DeviceHealthData>("device-health"), refetchInterval: 20_000 })
