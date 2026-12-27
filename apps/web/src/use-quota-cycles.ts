import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import * as api from "./api/usage";

export function useQuotaCycles(enabled = true) {
  const cycles = useQuery({
    enabled,
    queryKey: ["quota-cycles"],
    queryFn: api.cycles,
    refetchOnWindowFocus: false,
  });
  const { refetch } = cycles;
  const endExclusive =
    enabled && cycles.isSuccess
      ? api.currentCycle(cycles.data.data)?.endExclusive
      : undefined;
  useEffect(() => {
    if (!endExclusive) return;
    const end = Date.parse(endExclusive);
    if (!Number.isFinite(end)) return;
    let timer: number;
    function check() {
      window.clearTimeout(timer);
      const remaining = end - Date.now();
      if (remaining <= 0) {
        void refetch({ cancelRefetch: false });
      } else {
        // 月周期可能超过浏览器单次定时器的上限。
        timer = window.setTimeout(check, Math.min(remaining, 2_147_483_647));
      }
    }
    check();
    document.addEventListener("visibilitychange", check);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [endExclusive, refetch]);

  return cycles;
}
