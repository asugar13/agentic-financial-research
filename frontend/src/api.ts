export type Mode = "demo" | "ollama" | "bedrock";
export const providerNames: Record<Mode, string> = {
  ollama: "Local Ollama", bedrock: "Amazon Bedrock", demo: "Offline demo",
};

export interface Config {
  modes: Mode[];
  demo_question: string;
}

export interface ResearchRunRequest {
  question: string;
  mode: Mode;
  scope?: { symbols: string[]; start_date: string; end_date: string };
  max_tool_calls: number;
  review: boolean;
}

export interface Source {
  id: string;
  title: string;
  publisher: string;
  kind: string;
  url: string;
  excerpt: string;
  period_start: string;
  period_end: string;
}

export interface ResearchRunResponse {
  id: string;
  question: string;
  mode: Mode;
  status: "running" | "succeeded" | "failed";
  saved_at: string | null;
  events: string[];
  sources: Source[];
  report: {
    title: string;
    claims: { statement: string; kind: string; evidence_ids: string[] }[];
    limitations: string[];
  } | null;
  error: string | null;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch("/api/" + path, init);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = Array.isArray(body.detail)
      ? body.detail.map((issue: { msg: string }) => issue.msg).join(" ")
      : body.detail;
    throw new Error(detail || `Request failed (HTTP ${response.status}).`);
  }
  return response.json();
}

export type EventCategory =
  "earnings" | "guidance" | "legal" | "regulatory" | "management" | "deal" | "product" | "other";

export interface CompanyEvent {
  reported_date: string;
  scheduled_date: string | null;
  category: EventCategory;
  headline: string;
  why_it_matters: string;
  confidence: "low" | "medium" | "high" | null;
  sources: { title: string; url: string }[];
  upcoming: boolean;
  reaction: {
    from_date: string;
    to_date: string;
    stock_pct: number;
    benchmark_pct: number | null;
    excess_pct: number | null;
  } | null;
}

export interface SearchSettings {
  focus: string;
  include_domains: string[];
  exclude_domains: string[];
  num_results: 10 | 25;
}

// One cited brief per significant price move. "none" means the search worked but found nothing relevant.
export interface MoveBrief {
  ticker: string | null;
  from_date: string;
  move_date: string;
  status: "found" | "none" | "failed";
  news: MoveNews | null;
  error: string | null;
}

export interface MoveBriefs {
  briefs: MoveBrief[];
}

export interface MoveNews {
  ticker: string | null;
  from_date: string;
  move_date: string;
  searched_from: string;
  searched_to: string;
  searched_at: string;
  stale: boolean;
  summary: Finding | null;
  events: {
    reported_date: string;
    headline: string;
    relevance: string;
    sources: Citation[];
    confidence: "low" | "medium" | "high" | null;
  }[];
}

export interface WatchlistScan {
  start_date: string;
  end_date: string;
  benchmark: string;
  // Missing on scans saved by older versions of the page.
  settings?: SearchSettings;
  companies: {
    ticker: string;
    name: string | null;
    events: CompanyEvent[];
    error: string | null;
    scanned_at: string | null;
    stale: boolean;
  }[];
}

export interface PriceSeries {
  ticker: string;
  name: string | null;
  currency: string | null;
  prices: { date: string; close: number }[];
  change_pct: number | null;
  error: string | null;
  fetched_at: string | null;
  stale: boolean;
}

export interface WatchlistPrices {
  start_date: string;
  end_date: string;
  series: PriceSeries[];
}

export interface Citation {
  title: string;
  url: string;
}

export interface Finding {
  text: string;
  sources: Citation[];
  confidence: "low" | "medium" | "high" | null;
}

export interface EventExplanation {
  ticker: string;
  name: string | null;
  currency: string | null;
  reported_date: string;
  headline: string;
  summary: Finding;
  drivers: { point: string; evidence: string; sources: Citation[]; confidence: Finding["confidence"] }[];
  market_context: Finding;
  upcoming: Finding | null;
  sources: { title: string; url: string; published_date: string | null }[];
  prices: { date: string; close: number }[];
  reaction: CompanyEvent["reaction"];
  settings: SearchSettings;
  explained_at: string;
  stale: boolean;
}

export interface DiscoveredCompany {
  name: string;
  ticker: string;
  exchange: string | null;
  description: string;
  sources: Citation[];
  confidence: Finding["confidence"];
  last_close: number | null;
  currency: string | null;
}

export interface Discovery {
  query: string;
  companies: DiscoveredCompany[];
  dropped: string[];
  discovered_at: string;
  stale: boolean;
}

export interface StockAnswer {
  ticker: string;
  name: string | null;
  currency: string | null;
  question: string;
  start_date: string;
  end_date: string;
  answer: Finding;
  key_points: { point: string; evidence: string; sources: Citation[]; confidence: Finding["confidence"] }[];
  gaps: Finding | null;
  sources: { title: string; url: string; published_date: string | null }[];
  prices: { date: string; close: number }[];
  settings: SearchSettings;
  answered_at: string;
  stale: boolean;
}

export type MarketCategory = "monetary_policy" | "economic_data" | "trade_policy" | "geopolitics" | "markets" | "other";

export interface MarketEvent {
  reported_date: string;
  category: MarketCategory;
  headline: string;
  why_it_matters: string;
  sources: Citation[];
  confidence: Finding["confidence"];
  market_move: CompanyEvent["reaction"];
}

export interface MarketScan {
  start_date: string;
  end_date: string;
  events: MarketEvent[];
  benchmark: { date: string; close: number }[];
  scanned_at: string;
  stale: boolean;
}

export interface AlertStory {
  ticker: string;
  reported_date: string;
  headline: string;
  why_it_matters: string;
  materiality: "high" | "medium" | "low";
  confidence: "low" | "medium" | "high" | null;
  sources: Citation[];
  decision: "emailed" | "skipped";
  reason: string;
}

export interface AlertRun {
  id: string;
  checked_at: string;
  trigger: "schedule" | "manual";
  holdings: string[];
  searches: number;
  stories: AlertStory[];
  email: {
    id: string; subject: string; recipients: string[]; failed: string[]; delivery: "ses" | "preview"; error: string | null;
  } | null;
  errors: string[];
}

export interface AlertSettings {
  enabled: boolean;
  holdings: { ticker: string; name: string | null }[];
  recipients: string[];
}

export interface AlertStatus {
  settings: AlertSettings;
  interval_minutes: number | null;
  next_check_at: string | null;
  sender: string | null;
  delivery: "ses" | "preview";
  runs: AlertRun[];
}

export interface UpcomingEvent {
  ticker: string; // a holding, or "MARKET" for market-wide events
  event_date: string;
  date_status: "confirmed" | "expected";
  category: "earnings" | "product" | "regulatory" | "corporate" | "macro" | "other";
  event: string;
  why_it_matters: string;
  sources: Citation[];
  confidence: Finding["confidence"];
}

export interface UpcomingScan {
  start_date: string;
  end_date: string;
  tickers: string[];
  names: Record<string, string>;
  events: UpcomingEvent[];
  scanned_at: string;
  cost_dollars: number | null;
  stale: boolean;
}
