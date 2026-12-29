"use client";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { settleZone } from "@/lib/time-zone";

/** Shows the times of a screen again in the time zone of the viewer, if they were rendered before it was known. */
export function ViewerTimeZone() {
  const router = useRouter();
  useEffect(() => {
    if (settleZone()) router.refresh();
  }, [router]);
  return null;
}
