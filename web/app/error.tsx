"use client";
import { Screen } from "@/components/screen";
import { ErrorState } from "@/components/states";

export default function ScreenError({ retry }: { error: unknown; retry: () => void }) {
  return (
    <Screen title="This screen could not be loaded">
      <ErrorState message="The service did not answer as expected. Nothing you entered was changed." onRetry={retry} standing />
    </Screen>
  );
}
