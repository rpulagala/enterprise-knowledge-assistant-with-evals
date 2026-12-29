import Link from "next/link";
import { Screen } from "@/components/screen";

export default function NotFound() {
  return (
    <Screen title="There is nothing here" intro="The address is wrong, or you may not see this.">
      <Link className="button" href="/overview">
        Go to Overview
      </Link>
    </Screen>
  );
}
