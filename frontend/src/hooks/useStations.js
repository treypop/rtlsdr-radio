import { useState, useEffect, useCallback } from "react"
import { stationsApi, hdApi } from "@/lib/api"

export function useStations() {
  const [stations, setStations] = useState([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)

  // HD Radio probe state
  const [hdProbeResult, setHdProbeResult] = useState(null)
  const [hdProbing, setHdProbing] = useState(false)

  // Fetch all stations
  const fetchStations = useCallback(async () => {
    try {
      const data = await stationsApi.list()
      setStations(data)
    } catch (err) {
      setError("Failed to fetch stations")
    }
  }, [])

  // Initial fetch
  useEffect(() => {
    fetchStations()
  }, [fetchStations])

  // Add station
  const addStation = useCallback(
    async (stationData) => {
      setLoading(true)
      try {
        await stationsApi.create(stationData)
        await fetchStations()
        return true
      } catch (err) {
        setError("Failed to add station")
        return false
      } finally {
        setLoading(false)
      }
    },
    [fetchStations]
  )

  // Delete station
  const deleteStation = useCallback(
    async (stationId) => {
      try {
        await stationsApi.delete(stationId)
        await fetchStations()
        return true
      } catch (err) {
        setError("Failed to delete station")
        return false
      }
    },
    [fetchStations]
  )

  // Update station
  const updateStation = useCallback(
    async (stationId, updates) => {
      setLoading(true)
      try {
        await stationsApi.update(stationId, updates)
        await fetchStations()
        return true
      } catch (err) {
        setError("Failed to update station")
        return false
      } finally {
        setLoading(false)
      }
    },
    [fetchStations]
  )

  // Refresh station logo
  const refreshLogo = useCallback(
    async (stationId) => {
      try {
        const updatedStation = await stationsApi.refreshLogo(stationId)
        await fetchStations()
        return updatedStation
      } catch (err) {
        setError("Failed to refresh logo")
        return null
      }
    },
    [fetchStations]
  )

  // Probe an FM frequency for HD Radio programs
  const probeHd = useCallback(async (frequency) => {
    setHdProbing(true)
    setHdProbeResult(null)
    try {
      const data = await hdApi.probe(frequency)
      setHdProbeResult(data)
    } catch (err) {
      setError(err.message || "Failed to probe HD Radio frequency")
    } finally {
      setHdProbing(false)
    }
  }, [])

  // Add an HD Radio program (from a probe) as a station
  const addHdProgram = useCallback(
    async (program) => {
      const stationData = {
        name: program.name.trim(),
        station_type: "hd",
        frequency: program.frequency,
        hd_program: program.program,
      }
      return addStation(stationData)
    },
    [addStation]
  )

  // Clear error
  const clearError = useCallback(() => {
    setError(null)
  }, [])

  // Get stations by type
  const fmStations = stations.filter(
    (s) => s.station_type === "fm" || !s.station_type
  )
  const hdStations = stations.filter((s) => s.station_type === "hd")

  return {
    stations,
    fmStations,
    hdStations,
    loading,
    error,
    fetchStations,
    addStation,
    updateStation,
    deleteStation,
    refreshLogo,
    clearError,
    // HD Radio probe
    hdProbeResult,
    hdProbing,
    probeHd,
    addHdProgram,
  }
}
