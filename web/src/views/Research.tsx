import type { Portfolio } from "../api";
import { Pills } from "../ui";
import { Calendar } from "./Calendar";
import { Report } from "./Report";
import { Rotation } from "./Rotation";
import { Switch } from "./Switch";

export type ResearchTab = "report" | "replace" | "rotation" | "calendar";

const TABS: ResearchTab[] = ["report", "replace", "rotation", "calendar"];
const LABEL: Record<ResearchTab, string> = { report: "Reports", replace: "Replace", rotation: "Rotation", calendar: "Calendar" };

/** Background reading: stock reports, replacement ideas, sector rotation and the calendar. Context, not decisions. */
export function Research({ portfolio, ticker, setTicker, aiOn, tab, setTab }: {
  portfolio: Portfolio | null; ticker: string | null; setTicker: (t: string | null) => void; aiOn: boolean;
  tab: ResearchTab; setTab: (t: ResearchTab) => void;
}) {
  return (
    <div className="grid gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">Research</h2>
          <p className="mt-1 text-sm text-dim">Background on stocks and markets. None of this changes your plan.</p>
        </div>
        <Pills id="research-tab" options={TABS} value={tab} onChange={setTab} render={(t) => LABEL[t]} />
      </div>
      <div className="min-w-0">
        {tab === "report" && <Report portfolio={portfolio} ticker={ticker} setTicker={setTicker} aiOn={aiOn} />}
        {tab === "replace" && <Switch portfolio={portfolio} ticker={ticker} setTicker={setTicker} openReport={(t) => { setTicker(t); setTab("report"); }} />}
        {tab === "rotation" && <Rotation />}
        {tab === "calendar" && <Calendar openReport={(t) => { setTicker(t); setTab("report"); }} />}
      </div>
    </div>
  );
}
