import * as React from "react"
import { cn } from "@/lib/utils"
import { getImageUrl } from "@/lib/api"
import { AlbumArt } from "./AlbumArt"
import { MetadataDisplay } from "./MetadataDisplay"
import { PlaybackControls } from "./PlaybackControls"

export function NowPlaying({
  station,
  isPlaying,
  isPaused,
  loading,
  disabled,
  // HD Radio metadata
  hdMetadata,
  // Playback handlers
  onPlay,
  onPause,
  onStop,
  onResume,
  // Optional skip controls
  onPrevious,
  onNext,
  showSkipControls = false,
  className,
}) {
  const isHD = station?.station_type === "hd" || !!hdMetadata
  const hdProgram = hdMetadata?.program ?? station?.hd_program

  // Broadcast name for HD Radio (HD2+ gets a suffix so subchannels are distinguishable)
  const hdBroadcastName = hdMetadata?.station_name
    ? hdMetadata.program > 0
      ? `${hdMetadata.station_name} HD${hdMetadata.program + 1}`
      : hdMetadata.station_name
    : null

  // Get display values
  const stationName =
    station?.name ||
    hdBroadcastName ||
    (isPlaying ? "Radio" : "Not Playing")
  const frequency = station?.frequency

  // Get image
  const imageUrl = station?.image_url ? getImageUrl(station.image_url) : null

  return (
    <div
      className={cn(
        "flex flex-col items-center justify-center gap-6 p-8",
        className
      )}
    >
      {/* Album Art */}
      <AlbumArt
        imageUrl={imageUrl}
        motImage={hdMetadata?.image}
        motContentType={hdMetadata?.image_content_type}
        stationName={stationName}
        size="2xl"
      />

      {/* Metadata Display */}
      <MetadataDisplay
        stationName={stationName}
        frequency={frequency}
        dls={hdMetadata?.now_playing}
        signal={hdMetadata?.signal}
        audio={hdMetadata?.audio}
        pty={hdMetadata?.genre}
        isHD={isHD}
        hdProgram={hdProgram}
      />

      {/* Playback Controls */}
      <PlaybackControls
        isPlaying={isPlaying}
        isPaused={isPaused}
        loading={loading}
        disabled={disabled}
        onPlay={onPlay}
        onPause={onPause}
        onStop={onStop}
        onResume={onResume}
        onPrevious={onPrevious}
        onNext={onNext}
        showSkipControls={showSkipControls}
      />

      {/* Helper text when stopped */}
      {!isPlaying && !isPaused && disabled && (
        <p className="text-sm text-muted-foreground">
          Select a speaker to start playing
        </p>
      )}
    </div>
  )
}
