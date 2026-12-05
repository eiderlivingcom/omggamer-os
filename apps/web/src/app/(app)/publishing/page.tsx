import { redirect } from "next/navigation";

/** Publishing is a tab of AI Studio; old links and bookmarks end up there. */
export default function Page() {
  redirect("/ai-studio?tab=publishing");
}
