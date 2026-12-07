import { useQuery } from "@tanstack/react-query";

import { researchApi } from "../../app/api-client";

export function useTickerLab(
  workspaceId: string | undefined,
  ticker: string,
) {
  return useQuery({
    queryKey: ["research", "ticker-lab", workspaceId, ticker],
    queryFn: ({ signal }) => researchApi.tickerLab(workspaceId!, ticker, signal),
    enabled: Boolean(workspaceId && ticker),
    staleTime: 60_000,
  });
}
