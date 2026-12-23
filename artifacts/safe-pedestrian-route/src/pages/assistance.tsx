import { useState } from "react";
import { ArrowLeft, LocateFixed, MapPin } from "lucide-react";
import { Link } from "wouter";

import NearbyAssistancePanel from "@/components/nearby-assistance-panel";

type Coordinates = {
  latitude: number;
  longitude: number;
};

type LocationStatus = "idle" | "locating" | "ready" | "error";

export default function AssistancePage() {
  const [center, setCenter] = useState<Coordinates | null>(null);
  const [accuracyM, setAccuracyM] = useState<number | null>(null);
  const [locationStatus, setLocationStatus] = useState<LocationStatus>("idle");
  const [locationError, setLocationError] = useState("");

  const locateMe = () => {
    if (!navigator.geolocation) {
      setLocationStatus("error");
      setLocationError("This browser does not support location access.");
      return;
    }

    setLocationStatus("locating");
    setLocationError("");
    navigator.geolocation.getCurrentPosition(
      (position) => {
        setCenter({
          latitude: position.coords.latitude,
          longitude: position.coords.longitude,
        });
        setAccuracyM(position.coords.accuracy);
        setLocationStatus("ready");
      },
      (error) => {
        setLocationStatus("error");
        setLocationError(
          error.code === 1
            ? "Location permission was denied. Enable it in your browser settings and try again."
            : error.code === 2
              ? "Your current location is unavailable. Try again where GPS reception is better."
              : "Location request timed out. Try again.",
        );
      },
      { enableHighAccuracy: true, timeout: 15_000, maximumAge: 30_000 },
    );
  };

  return (
    <main className="min-h-[100dvh] bg-background px-4 py-6 text-foreground sm:px-6 lg:px-8">
      <div className="mx-auto max-w-6xl">
        <Link
          href="/"
          className="inline-flex items-center gap-2 rounded-lg px-2 py-1 text-sm font-semibold text-muted-foreground transition hover:bg-muted hover:text-foreground"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to SafeWalk
        </Link>

        <header className="mt-5 flex flex-col gap-3 border-b border-border pb-5 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.16em] text-primary">
              Objective 4 · Journey assistance
            </p>
            <h1 className="mt-1 text-3xl font-extrabold tracking-tight sm:text-4xl">
              Nearby assistance
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">
              Find mapped police stations, hospitals, pharmacies and public transport near your current position.
            </p>
          </div>
          <button
            type="button"
            onClick={locateMe}
            disabled={locationStatus === "locating"}
            className="inline-flex min-h-11 items-center justify-center gap-2 rounded-xl bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground transition hover:opacity-90 disabled:cursor-wait disabled:opacity-60"
          >
            <LocateFixed className="h-4 w-4" />
            {locationStatus === "locating" ? "Locating…" : center ? "Refresh my location" : "Use my location"}
          </button>
        </header>

        {center && (
          <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl bg-muted/70 px-4 py-3 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
              <MapPin className="h-3.5 w-3.5" />
              Location ready
            </span>
            <span>GPS accuracy ±{Math.round(accuracyM ?? 0)} m</span>
            <span>{center.latitude.toFixed(5)}, {center.longitude.toFixed(5)}</span>
          </div>
        )}

        {locationError && (
          <div role="alert" className="mt-4 rounded-xl border border-destructive/30 bg-destructive/5 px-4 py-3 text-sm text-destructive">
            {locationError}
          </div>
        )}

        {!center && locationStatus === "idle" && (
          <div className="mt-5 rounded-2xl border border-dashed border-border bg-card p-6 text-center">
            <LocateFixed className="mx-auto h-8 w-8 text-muted-foreground" />
            <h2 className="mt-3 text-base font-bold">Start with your location</h2>
            <p className="mx-auto mt-1 max-w-md text-sm text-muted-foreground">
              Select “Use my location” to give the assistance finder a search centre. Your location is only requested after you press the button.
            </p>
          </div>
        )}

        <div className="mt-5">
          <NearbyAssistancePanel center={center} />
        </div>

        <p className="mt-5 text-xs leading-5 text-muted-foreground">
          Location access requires browser permission and a secure connection. This page performs foreground location lookup only; it is not a background tracking or emergency dispatch service.
        </p>
      </div>
    </main>
  );
}
