import { useState, useEffect, useCallback } from "react"
import { hdApi } from "@/lib/api"

export function useHDMetadata(isHDPlaying) {
  const [metadata, setMetadata] = useState(null)
  const [loading, setLoading] = useState(false)

  // Fetch HD Radio metadata (station info, ID3 track data, signal, artwork)
  const fetchMetadata = useCallback(async () => {
    if (!isHDPlaying) return

    setLoading(true)
    try {
      const data = await hdApi.metadata()
      setMetadata(data)
    } catch (err) {
      console.debug("Failed to fetch HD Radio metadata:", err)
    } finally {
      setLoading(false)
    }
  }, [isHDPlaying])

  // Poll metadata while playing HD Radio
  useEffect(() => {
    if (isHDPlaying) {
      fetchMetadata()
      const metadataInterval = setInterval(fetchMetadata, 5000)
      return () => clearInterval(metadataInterval)
    } else {
      setMetadata(null)
    }
  }, [isHDPlaying, fetchMetadata])

  const clearMetadata = useCallback(() => {
    setMetadata(null)
  }, [])

  return {
    metadata,
    loading,
    fetchMetadata,
    clearMetadata,
    // Convenience accessors
    nowPlaying: metadata?.now_playing,
    stationName: metadata?.station_name,
    signal: metadata?.signal,
    audio: metadata?.audio,
    genre: metadata?.genre,
    isPlaying: metadata?.is_playing,
  }
}
