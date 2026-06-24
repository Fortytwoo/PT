import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import {
  Activity,
  ArrowDownToLine,
  CheckCircle2,
  Database,
  Download,
  Filter,
  Gauge,
  HardDrive,
  Play,
  RefreshCw,
  Search,
  Send,
  Server,
  Settings2,
  ShieldCheck,
  SlidersHorizontal,
  Table2,
  TrendingUp
} from "lucide-react";

type WeightKey = "base" | "official" | "rarity" | "age" | "disk" | "download";

type Config = {
  mode: string;
  keyword: string;
  pages: number;
  pageSize: number;
  diskLimitGb: number;
  maxDownloadGb: string;
  minShareRate: number;
  reserveSpaceGb: number;
  useQbDisk: boolean;
  topN: number;
  outsideLimit: number;
  minSizeGb: number;
  maxSeeders: string;
  officialOnly: boolean;
  useSample: boolean;
  numericSizeUnit: "auto" | "bytes" | "gb";
  strategies: string[];
  weights: Record<WeightKey, number>;
};

type QbDisk = {
  configured: boolean;
  ok: boolean;
  freeGb: number | null;
  totalGb: number | null;
  usedGb: number | null;
  message: string;
  source: string;
};

type UserStats = {
  configured: boolean;
  ok: boolean;
  uid: string | null;
  username: string | null;
  bonusPoints: number | null;
  hourlyBonus: number | null;
  currentBaseA: number | null;
  currentOfficialP: number | null;
  seedingCount: number | null;
  seedingSizeGb: number | null;
  leecherCount: number | null;
  uploadedGb: number | null;
  downloadedGb: number | null;
  shareRate: number | null;
  updatedAt: string | null;
  message: string;
};

type BackendConfig = {
  baseUrl: string;
  authConfigured: boolean;
  apiKeyConfigured: boolean;
  cookieConfigured: boolean;
  currentHourlyBonus: number;
  defaultDiskLimitGb: number | null;
  defaultReserveSpaceGb: number;
  qbDisk: QbDisk;
  userStats: UserStats;
};

type Summary = {
  candidates: number;
  selected: number;
  top50: number;
  outside: number;
  rejected: number;
  sourcePages: number;
  diskGb: number;
  diskLimitGb: number | null;
  rawDiskLimitGb: number | null;
  reserveSpaceGb: number;
  diskLimitSource: string;
  diskFit: boolean;
  diskRemainingAfterPlan: number | null;
  downloadGb: number;
  downloadLimitGb: number | null;
  downloadLimitSource: string;
  downloadFit: boolean;
  downloadRemainingAfterPlan: number | null;
  minShareRate: number | null;
  projectedDownloadedGb: number | null;
  projectedShareRate: number | null;
  qbDisk: QbDisk | null;
  userStats: UserStats | null;
  baseA: number;
  officialQ: number;
  officialPPercent: number;
  hourlyBonus: number;
  currentBaseA: number | null;
  currentOfficialP: number | null;
  currentHourlyBonus: number;
  estimatedHourlyGain: number;
  projectedHourlyBonus: number;
};

type RecommendationRow = {
  rank: number;
  selection_rank: number | null;
  zone: "TOP50" | "OUTSIDE" | "REJECT";
  id: string;
  name: string;
  official: boolean;
  size_gb: number;
  disk_cost_gb: number;
  download_cost_gb: number;
  download_multiplier: number;
  discount_label: string;
  seeders: number;
  age_weeks: number;
  top50_score: number;
  outside_score: number;
  base_per_gb: number;
  official_per_gb: number;
  bonus_per_download_gb: number;
  time_factor: number;
  rarity_score: number;
  recommendation_type: string;
  estimated_hourly_gain: number;
  resource_share_percent: number | null;
  resource_impact: string;
  download_impact: string;
  reason: string;
};

type ResultPayload = {
  summary: Summary;
  recommendations: RecommendationRow[];
};

type PushResultRow = {
  id: string;
  name: string | null;
  ok: boolean;
  message: string;
};

type PushResultPayload = {
  ok: boolean;
  requested: number;
  succeeded: number;
  failed: number;
  paused: boolean;
  category: string | null;
  tags: string | null;
  results: PushResultRow[];
};

const zoneLabels: Record<"all" | RecommendationRow["zone"], string> = {
  all: "全部",
  TOP50: "TOP50",
  OUTSIDE: "外部",
  REJECT: "未选"
};

const diskSourceLabels: Record<string, string> = {
  qb: "qB",
  env: "环境",
  request: "备用",
  "env-default": "默认",
  unlimited: "不限"
};

const weightLabels: Record<WeightKey, string> = {
  base: "基础",
  official: "官方",
  rarity: "稀缺",
  age: "时间",
  disk: "磁盘",
  download: "下载"
};

const defaultConfig: Config = {
  mode: "all",
  keyword: "",
  pages: 2,
  pageSize: 100,
  diskLimitGb: 5000,
  maxDownloadGb: "",
  minShareRate: 1,
  reserveSpaceGb: 0,
  useQbDisk: true,
  topN: 50,
  outsideLimit: 50,
  minSizeGb: 0,
  maxSeeders: "",
  officialOnly: false,
  useSample: true,
  numericSizeUnit: "auto",
  strategies: ["SEEDERS:ASC", "SIZE:DESC", "CREATED_DATE:ASC"],
  weights: {
    base: 0.45,
    official: 0.3,
    rarity: 0.05,
    age: 0.05,
    disk: 0.05,
    download: 0.1
  }
};

const metricFormat = new Intl.NumberFormat("en-US", {
  maximumFractionDigits: 2
});

function numberValue(value: string, fallback: number): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function formatGb(value: number | null | undefined) {
  return value == null ? "未取得" : `${metricFormat.format(value)} GB`;
}

function formatGain(value: number | null | undefined) {
  if (value == null) return "+0";
  if (value > 0 && value < 0.001) return "+<0.001";
  if (value > 0 && value < 0.01) return `+${value.toFixed(4)}`;
  return `+${metricFormat.format(value)}`;
}

function downloadText(filename: string, content: string, type: string) {
  const blob = new Blob([content], { type });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

function rowsToCsv(rows: RecommendationRow[]) {
  const headers = [
    "rank",
    "zone",
    "recommendation_type",
    "id",
    "official",
    "size_gb",
    "disk_cost_gb",
    "download_cost_gb",
    "download_multiplier",
    "discount_label",
    "seeders",
    "age_weeks",
    "estimated_hourly_gain",
    "resource_share_percent",
    "reason",
    "name"
  ];
  const escape = (value: unknown) => `"${String(value ?? "").replace(/"/g, '""')}"`;
  return [
    headers.join(","),
    ...rows.map((row) => headers.map((key) => escape(row[key as keyof RecommendationRow])).join(","))
  ].join("\n");
}

function App() {
  const [config, setConfig] = useState<Config>(defaultConfig);
  const [backendConfig, setBackendConfig] = useState<BackendConfig | null>(null);
  const [result, setResult] = useState<ResultPayload | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [checkedIds, setCheckedIds] = useState<Set<string>>(() => new Set());
  const [activeZone, setActiveZone] = useState<"all" | "TOP50" | "OUTSIDE">("all");
  const [status, setStatus] = useState<"idle" | "loading" | "success" | "error">("idle");
  const [message, setMessage] = useState("正在读取后端配置...");
  const [pushStatus, setPushStatus] = useState<"idle" | "loading" | "success" | "error">("idle");
  const [pushMessage, setPushMessage] = useState("生成推荐后可推送选中种子到 qB。");
  const [pushResult, setPushResult] = useState<PushResultPayload | null>(null);
  const [pushPaused, setPushPaused] = useState(true);
  const [pushCategory, setPushCategory] = useState("");
  const [pushTags, setPushTags] = useState("mteam,recommend");

  useEffect(() => {
    let active = true;
    async function loadConfig() {
      try {
        const response = await fetch("/api/config");
        const payload: BackendConfig = await response.json();
        if (!response.ok) {
          throw new Error("后端配置读取失败。");
        }
        if (!active) return;
        setBackendConfig(payload);
        setConfig((current) => ({
          ...current,
          diskLimitGb: payload.defaultDiskLimitGb ?? current.diskLimitGb,
          reserveSpaceGb: payload.defaultReserveSpaceGb ?? current.reserveSpaceGb,
          useSample: !payload.authConfigured
        }));
        setMessage(
          payload.userStats?.ok
            ? `已读取最新状态：时魔 ${metricFormat.format(payload.userStats.hourlyBonus ?? 0)} / 小时，魔力 ${metricFormat.format(payload.userStats.bonusPoints ?? 0)}。`
            : payload.authConfigured
              ? "后端授权已配置，可以生成实时推荐。"
              : "未检测到后端授权，当前使用样例数据。"
        );
      } catch (error) {
        if (!active) return;
        setStatus("error");
        setMessage(error instanceof Error ? error.message : "后端配置读取失败。");
      }
    }
    loadConfig();
    return () => {
      active = false;
    };
  }, []);

  const rows = result?.recommendations ?? [];
  const visibleRows = useMemo(() => {
    if (activeZone === "all") {
      return rows;
    }
    return rows.filter((row) => row.zone === activeZone);
  }, [activeZone, rows]);
  const selectedPushRows = useMemo(
    () => rows.filter((row) => checkedIds.has(row.id)),
    [checkedIds, rows]
  );
  const allVisibleSelected = visibleRows.length > 0 && visibleRows.every((row) => checkedIds.has(row.id));

  const selectedRow = useMemo(
    () => rows.find((row) => row.id === selectedId) ?? rows[0],
    [rows, selectedId]
  );

  const summary = result?.summary;
  const qbDisk = summary?.qbDisk ?? backendConfig?.qbDisk ?? null;
  const userStats = summary?.userStats?.ok
    ? summary.userStats
    : backendConfig?.userStats?.ok
      ? backendConfig.userStats
      : summary?.userStats ?? backendConfig?.userStats ?? null;
  const currentHourly = summary?.currentHourlyBonus && summary.currentHourlyBonus > 0
    ? summary.currentHourlyBonus
    : userStats?.hourlyBonus ?? backendConfig?.currentHourlyBonus ?? 0;
  const diskLimitSource = summary?.diskLimitSource ?? (qbDisk?.ok ? qbDisk.source : "request");
  const resourceShare = summary?.diskLimitGb ? Math.min((summary.diskGb / summary.diskLimitGb) * 100, 100) : 0;

  const updateConfig = <K extends keyof Config>(key: K, value: Config[K]) => {
    setConfig((current) => ({ ...current, [key]: value }));
  };

  const updateWeight = (key: WeightKey, value: number) => {
    setConfig((current) => ({
      ...current,
      weights: { ...current.weights, [key]: value }
    }));
  };

  const togglePushRow = (id: string, checked: boolean) => {
    setCheckedIds((current) => {
      const next = new Set(current);
      if (checked) {
        next.add(id);
      } else {
        next.delete(id);
      }
      return next;
    });
  };

  const toggleVisibleRows = (checked: boolean) => {
    setCheckedIds((current) => {
      const next = new Set(current);
      visibleRows.forEach((row) => {
        if (checked) {
          next.add(row.id);
        } else {
          next.delete(row.id);
        }
      });
      return next;
    });
  };

  const selectTop50Rows = () => {
    setCheckedIds(new Set(rows.filter((row) => row.zone === "TOP50").map((row) => row.id)));
  };

  const clearPushRows = () => {
    setCheckedIds(new Set());
  };

  async function runRecommendation() {
    setStatus("loading");
    setMessage("正在计算推荐计划...");
    try {
      const response = await fetch("/api/recommend", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...config,
          maxDownloadGb: config.maxDownloadGb ? numberValue(config.maxDownloadGb, 0) : null,
          maxSeeders: config.maxSeeders ? numberValue(config.maxSeeders, 0) : null
        })
      });
      const payload: ResultPayload & { error?: string } = await response.json();
      if (!response.ok) {
        throw new Error(payload.error || "推荐请求失败。");
      }
      setResult(payload);
      setSelectedId(payload.recommendations?.[0]?.id ?? null);
      const defaultPushIds = payload.recommendations
        .filter((row) => row.zone === "TOP50")
        .map((row) => row.id);
      setCheckedIds(new Set(defaultPushIds));
      setPushResult(null);
      setPushStatus("idle");
      setPushMessage(`已默认选中 ${defaultPushIds.length} 个 TOP50 推荐，可推送到 qB。`);
      setStatus("success");
      setMessage(`完成 ${payload.summary.candidates} 个候选种子的推荐排序。`);
    } catch (error) {
      setStatus("error");
      setMessage(error instanceof Error ? error.message : "未知错误。");
    }
  }

  async function pushSelectedToQb() {
    if (!selectedPushRows.length) {
      setPushStatus("error");
      setPushMessage("请先勾选要推送的种子。");
      return;
    }

    setPushStatus("loading");
    setPushMessage(`正在推送 ${selectedPushRows.length} 个种子到 qB...`);
    try {
      const response = await fetch("/api/qb/push", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          torrents: selectedPushRows.map((row) => ({ id: row.id, name: row.name })),
          paused: pushPaused,
          category: pushCategory.trim() || null,
          tags: pushTags.trim() || null
        })
      });
      const payload: PushResultPayload & { error?: string } = await response.json();
      if (!response.ok) {
        throw new Error(payload.error || "qB 推送失败。");
      }
      setPushResult(payload);
      setPushStatus(payload.failed > 0 ? "error" : "success");
      setPushMessage(
        `推送完成：成功 ${payload.succeeded}/${payload.requested}`
        + (payload.failed > 0 ? `，失败 ${payload.failed}` : "")
        + (payload.paused ? "，已暂停添加。" : "，已开始任务。")
      );
    } catch (error) {
      setPushStatus("error");
      setPushResult(null);
      setPushMessage(error instanceof Error ? error.message : "qB 推送失败。");
    }
  }

  function exportJson() {
    if (!result) return;
    downloadText("mteam-recommendations.json", JSON.stringify(result, null, 2), "application/json");
  }

  function exportCsv() {
    if (!result) return;
    downloadText("mteam-recommendations.csv", rowsToCsv(result.recommendations), "text/csv");
  }

  return (
    <main className="app-shell">
      <aside className="settings-rail">
        <div className="brand-row">
          <div className="brand-mark">
            <Database size={20} />
          </div>
          <div>
            <h1>保种推荐计划</h1>
            <p>M-Team 时魔效率排序</p>
          </div>
        </div>

        <section className="rail-section">
          <SectionTitle icon={<Server size={15} />} title="后端状态" />
          <StatusPill label="M-Team 授权" state={backendConfig?.authConfigured ? "ok" : "warn"} value={backendConfig?.authConfigured ? "已配置" : "样例"} />
          <StatusPill label="qB 磁盘" state={qbDisk?.ok ? "ok" : "warn"} value={qbDisk?.ok ? "已连接" : "备用"} />
          <StatusPill label="用户状态" state={userStats?.ok ? "ok" : "warn"} value={userStats?.ok ? "已同步" : "未取得"} />
          <div className="config-line">
            <span>基础 URL</span>
            <strong>{backendConfig?.baseUrl ?? "读取中"}</strong>
          </div>
          <Toggle
            label="使用样例数据"
            checked={config.useSample}
            onChange={(checked) => updateConfig("useSample", checked)}
          />
        </section>

        <section className="rail-section">
          <SectionTitle icon={<Settings2 size={15} />} title="搜索范围" />
          <div className="two-col">
            <NumberField label="页数" value={config.pages} min={1} max={20} onChange={(value) => updateConfig("pages", value)} />
            <NumberField label="每页数量" value={config.pageSize} min={1} max={200} onChange={(value) => updateConfig("pageSize", value)} />
          </div>
          <label className="field">
            <span>关键词</span>
            <input
              value={config.keyword}
              placeholder="可选"
              onChange={(event) => updateConfig("keyword", event.target.value)}
            />
          </label>
          <label className="field">
            <span>拉取策略</span>
            <input
              value={config.strategies.join(", ")}
              onChange={(event) =>
                updateConfig(
                  "strategies",
                  event.target.value
                    .split(",")
                    .map((part) => part.trim())
                    .filter(Boolean)
                )
              }
            />
          </label>
        </section>

        <section className="rail-section">
          <SectionTitle icon={<HardDrive size={15} />} title="资源预算" />
          <Toggle
            label="参考 qB 剩余空间"
            checked={config.useQbDisk}
            onChange={(checked) => updateConfig("useQbDisk", checked)}
          />
          <div className="two-col">
            <NumberField label="备用 GB" value={config.diskLimitGb} min={1} onChange={(value) => updateConfig("diskLimitGb", value)} />
            <NumberField label="保留 GB" value={config.reserveSpaceGb} min={0} onChange={(value) => updateConfig("reserveSpaceGb", value)} />
          </div>
          <div className="two-col">
            <label className="field">
              <span>最大下载 GB</span>
              <input
                inputMode="decimal"
                value={config.maxDownloadGb}
                placeholder="按分享率"
                onChange={(event) => updateConfig("maxDownloadGb", event.target.value)}
              />
            </label>
            <NumberField label="最低分享率" value={config.minShareRate} min={0} onChange={(value) => updateConfig("minShareRate", value)} />
          </div>
          <div className="two-col">
            <NumberField label="TOP 名额" value={config.topN} min={1} onChange={(value) => updateConfig("topN", value)} />
            <NumberField label="外部官方" value={config.outsideLimit} min={0} onChange={(value) => updateConfig("outsideLimit", value)} />
          </div>
        </section>

        <section className="rail-section">
          <SectionTitle icon={<Filter size={15} />} title="候选过滤" />
          <div className="two-col">
            <NumberField label="最小 GB" value={config.minSizeGb} min={0} onChange={(value) => updateConfig("minSizeGb", value)} />
            <label className="field">
              <span>最大做种</span>
              <input
                inputMode="numeric"
                value={config.maxSeeders}
                placeholder="不限"
                onChange={(event) => updateConfig("maxSeeders", event.target.value)}
              />
            </label>
          </div>
          <Toggle
            label="仅官方种"
            checked={config.officialOnly}
            onChange={(checked) => updateConfig("officialOnly", checked)}
          />
        </section>

        <section className="rail-section">
          <SectionTitle icon={<SlidersHorizontal size={15} />} title="评分权重" />
          {(["base", "official", "rarity", "age", "disk", "download"] as WeightKey[]).map((key) => (
            <WeightSlider key={key} label={weightLabels[key]} value={config.weights[key]} onChange={(value) => updateWeight(key, value)} />
          ))}
        </section>
      </aside>

      <section className="workspace">
        <header className="command-bar">
          <div>
            <div className="section-kicker">推荐工作台</div>
            <h2>种子推荐与资源预估</h2>
          </div>
          <div className="command-actions">
            <button className="secondary-button" onClick={exportCsv} disabled={!result}>
              <Download size={16} />
              CSV
            </button>
            <button className="secondary-button" onClick={exportJson} disabled={!result}>
              <ArrowDownToLine size={16} />
              JSON
            </button>
            <button
              className="secondary-button"
              onClick={pushSelectedToQb}
              disabled={!result || !selectedPushRows.length || pushStatus === "loading"}
            >
              {pushStatus === "loading" ? <RefreshCw size={16} className="spin" /> : <Send size={16} />}
              推送选中 {selectedPushRows.length ? `(${selectedPushRows.length})` : ""}
            </button>
            <button className="primary-button" onClick={runRecommendation} disabled={status === "loading"}>
              {status === "loading" ? <RefreshCw size={16} className="spin" /> : <Play size={16} />}
              生成推荐
            </button>
          </div>
        </header>

        <StatusLine status={status} message={message} />

        <div className="metric-strip">
          <Metric label="当前魔力值" value={userStats?.bonusPoints ?? 0} />
          <Metric label="当前时魔 / 小时" value={currentHourly} />
          <Metric label="预计提升 / 小时" value={summary?.estimatedHourlyGain ?? 0} strong />
          <Metric label="预期时魔 / 小时" value={summary?.projectedHourlyBonus ?? backendConfig?.currentHourlyBonus ?? 0} strong />
          <Metric label="预计计下载" value={formatGb(summary?.downloadGb ?? 0)} />
          <Metric label="预期分享率" value={summary?.projectedShareRate == null ? "未取得" : metricFormat.format(summary.projectedShareRate)} />
        </div>

        <section className="plan-summary">
          <div className="budget-panel">
            <div className="budget-head">
              <div>
                <span>磁盘来源</span>
                <strong>{diskSourceLabels[diskLimitSource] ?? diskLimitSource}</strong>
              </div>
              <div>
                <span>可用预算</span>
                <strong>{formatGb(summary?.diskLimitGb ?? backendConfig?.defaultDiskLimitGb)}</strong>
              </div>
            </div>
            <div className="budget-track">
              <span style={{ width: `${resourceShare}%` }} />
            </div>
          </div>
          <div className="summary-counts">
            <Metric label="候选数" value={summary?.candidates ?? 0} />
            <Metric label="当前做种" value={userStats?.seedingCount ?? 0} />
            <Metric label="下载余量" value={formatGb(summary?.downloadRemainingAfterPlan)} />
            <Metric label="磁盘余量" value={formatGb(summary?.diskRemainingAfterPlan)} />
          </div>
        </section>

        <section className="table-region">
          <div className="table-toolbar">
            <div className="toolbar-title">
              <Table2 size={17} />
              推荐种子
            </div>
            <div className="toolbar-controls">
              <div className="selection-tools" aria-label="推送选择">
                <span>已选 {selectedPushRows.length}</span>
                <button onClick={selectTop50Rows} disabled={!rows.length}>TOP50</button>
                <button onClick={() => toggleVisibleRows(true)} disabled={!visibleRows.length}>当前页</button>
                <button onClick={clearPushRows} disabled={!selectedPushRows.length}>清空</button>
              </div>
              <div className="zone-tabs" role="tablist" aria-label="结果区域">
                {(["all", "TOP50", "OUTSIDE"] as const).map((zone) => (
                  <button
                    key={zone}
                    className={activeZone === zone ? "active" : ""}
                    onClick={() => setActiveZone(zone)}
                  >
                    {zoneLabels[zone]}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="results-table-wrap">
            <table className="results-table">
              <thead>
                <tr>
                  <th>
                    <input
                      aria-label="选择当前列表"
                      type="checkbox"
                      checked={allVisibleSelected}
                      onChange={(event) => toggleVisibleRows(event.target.checked)}
                    />
                  </th>
                  <th>推荐</th>
                  <th>类型</th>
                  <th>体积</th>
                  <th>计下载</th>
                  <th>做种</th>
                  <th>周龄</th>
                  <th>预计提升</th>
                  <th>占用</th>
                  <th>推荐理由</th>
                  <th>名称</th>
                </tr>
              </thead>
              <tbody>
                {visibleRows.length ? (
                  visibleRows.map((row) => (
                    <tr
                      key={row.id}
                      className={selectedRow?.id === row.id ? "selected" : ""}
                      onClick={() => setSelectedId(row.id)}
                    >
                      <td className="select-cell" onClick={(event) => event.stopPropagation()}>
                        <input
                          aria-label={`选择 ${row.name}`}
                          type="checkbox"
                          checked={checkedIds.has(row.id)}
                          onChange={(event) => togglePushRow(row.id, event.target.checked)}
                        />
                      </td>
                      <td>#{row.rank}</td>
                      <td><ZoneLabel zone={row.zone} label={row.recommendation_type} /></td>
                      <td>{metricFormat.format(row.size_gb)} GB</td>
                      <td>{formatGb(row.download_cost_gb)}</td>
                      <td>{row.seeders}</td>
                      <td>{metricFormat.format(row.age_weeks)}</td>
                      <td className="gain-cell">{formatGain(row.estimated_hourly_gain)}</td>
                      <td>{row.resource_impact}</td>
                      <td className="reason-cell">{row.reason}</td>
                      <td className="torrent-name">{row.name}</td>
                    </tr>
                  ))
                ) : (
                  <tr>
                    <td colSpan={11} className="empty-state">
                      暂无推荐结果。
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      </section>

      <aside className="insight-panel">
        <SectionTitle icon={<ShieldCheck size={15} />} title="推荐解释" />
        <div className="strategy-box">
          <div className="strategy-row">
            <span>TOP 规则</span>
            <strong>前 {config.topN} 个基础位</strong>
          </div>
          <div className="strategy-row">
            <span>磁盘口径</span>
            <strong>{config.useQbDisk ? "qB 优先" : "备用预算"}</strong>
          </div>
          <div className="strategy-row">
            <span>保留空间</span>
            <strong>{formatGb(config.reserveSpaceGb)}</strong>
          </div>
        </div>

        <section className="push-panel">
          <SectionTitle icon={<Send size={15} />} title="qB 推送" />
          <div className="strategy-row">
            <span>待推送</span>
            <strong>{selectedPushRows.length} 个</strong>
          </div>
          <Toggle
            label="暂停添加"
            checked={pushPaused}
            onChange={(checked) => setPushPaused(checked)}
          />
          <label className="field">
            <span>分类</span>
            <input
              value={pushCategory}
              placeholder="可选"
              onChange={(event) => setPushCategory(event.target.value)}
            />
          </label>
          <label className="field">
            <span>标签</span>
            <input
              value={pushTags}
              placeholder="可选，逗号分隔"
              onChange={(event) => setPushTags(event.target.value)}
            />
          </label>
          <button
            className="primary-button push-button"
            onClick={pushSelectedToQb}
            disabled={!result || !selectedPushRows.length || pushStatus === "loading"}
          >
            {pushStatus === "loading" ? <RefreshCw size={16} className="spin" /> : <Send size={16} />}
            推送至 qB
          </button>
          <div className={`push-status ${pushStatus}`}>
            {pushMessage}
          </div>
          {pushResult ? (
            <div className="push-result-list">
              {pushResult.results.slice(0, 6).map((item) => (
                <div key={item.id} className={item.ok ? "ok" : "error"}>
                  <span>{item.ok ? "成功" : "失败"}</span>
                  <strong>{item.name || item.id}</strong>
                  <em>{item.message}</em>
                </div>
              ))}
              {pushResult.results.length > 6 ? (
                <p>另有 {pushResult.results.length - 6} 条结果未展开。</p>
              ) : null}
            </div>
          ) : null}
        </section>

        {selectedRow ? (
          <div className="row-inspector">
            <div className="row-heading">
              <ZoneLabel zone={selectedRow.zone} label={selectedRow.recommendation_type} />
              <strong>#{selectedRow.rank}</strong>
            </div>
            <h3>{selectedRow.name}</h3>
            <div className="explain-grid">
              <Metric label="预计提升" value={formatGain(selectedRow.estimated_hourly_gain)} />
              <Metric label="占用空间" value={formatGb(selectedRow.disk_cost_gb)} />
              <Metric label="计入下载" value={formatGb(selectedRow.download_cost_gb)} />
              <Metric label="下载折扣" value={selectedRow.discount_label} />
            </div>
            <div className="share-meter">
              <span style={{ width: `${Math.min(selectedRow.resource_share_percent ?? 0, 100)}%` }} />
            </div>
            <p className="insight-copy">{selectedRow.reason}</p>
            <div className="signal-list">
              <Signal icon={<TrendingUp size={14} />} label="官方收益" value={selectedRow.official ? metricFormat.format(selectedRow.official_per_gb) : "无"} />
              <Signal icon={<HardDrive size={14} />} label="下载效率" value={metricFormat.format(selectedRow.bonus_per_download_gb)} />
              <Signal icon={<Gauge size={14} />} label="稀缺度" value={metricFormat.format(selectedRow.rarity_score)} />
              <Signal icon={<Activity size={14} />} label="时间因子" value={metricFormat.format(selectedRow.time_factor)} />
            </div>
          </div>
        ) : (
          <div className="row-inspector muted">
            <Search size={24} />
            <p>等待推荐结果。</p>
          </div>
        )}

        <section className="filter-summary">
          <SectionTitle icon={<HardDrive size={15} />} title="当前账号状态" />
          <div className="filter-line">
            <span>当前魔力</span>
            <strong>{metricFormat.format(userStats?.bonusPoints ?? 0)}</strong>
          </div>
          <div className="filter-line">
            <span>当前时魔</span>
            <strong>{metricFormat.format(currentHourly)} / 小时</strong>
          </div>
          <div className="filter-line">
            <span>当前做种</span>
            <strong>{userStats?.seedingCount ?? 0} 个 / {formatGb(userStats?.seedingSizeGb)}</strong>
          </div>
          <div className="filter-line">
            <span>当前分享率</span>
            <strong>{metricFormat.format(userStats?.shareRate ?? 0)}</strong>
          </div>
          <div className="filter-line">
            <span>预期分享率</span>
            <strong>{summary?.projectedShareRate == null ? "未取得" : metricFormat.format(summary.projectedShareRate)}</strong>
          </div>
        </section>
      </aside>
    </main>
  );
}

function SectionTitle({ icon, title }: { icon: ReactNode; title: string }) {
  return (
    <div className="section-title">
      {icon}
      <span>{title}</span>
    </div>
  );
}

function NumberField({
  label,
  value,
  min,
  max,
  onChange
}: {
  label: string;
  value: number;
  min?: number;
  max?: number;
  onChange: (value: number) => void;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <input
        type="number"
        min={min}
        max={max}
        value={value}
        onChange={(event) => onChange(numberValue(event.target.value, value))}
      />
    </label>
  );
}

function Toggle({
  label,
  checked,
  onChange
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <label className="toggle-row">
      <span>{label}</span>
      <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
    </label>
  );
}

function WeightSlider({
  label,
  value,
  onChange
}: {
  label: string;
  value: number;
  onChange: (value: number) => void;
}) {
  return (
    <label className="weight-row">
      <span>{label}</span>
      <input
        type="range"
        min="0"
        max="1"
        step="0.01"
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
      />
      <strong>{value.toFixed(2)}</strong>
    </label>
  );
}

function Metric({ label, value, strong }: { label: string; value: number | string; strong?: boolean }) {
  const displayValue = typeof value === "number" ? metricFormat.format(value) : value;
  return (
    <div className={strong ? "metric strong" : "metric"}>
      <span>{label}</span>
      <strong>{displayValue}</strong>
    </div>
  );
}

function StatusLine({ status, message }: { status: string; message: string }) {
  return (
    <div className={`status-line ${status}`}>
      <CheckCircle2 size={16} />
      <span>{message}</span>
    </div>
  );
}

function StatusPill({ label, value, state }: { label: string; value: string; state: "ok" | "warn" }) {
  return (
    <div className="status-pill">
      <span>{label}</span>
      <strong className={state}>{value}</strong>
    </div>
  );
}

function ZoneLabel({ zone, label }: { zone: RecommendationRow["zone"]; label?: string }) {
  return <span className={`zone-label ${zone.toLowerCase()}`}>{label ?? zoneLabels[zone]}</span>;
}

function Signal({ icon, label, value }: { icon: ReactNode; label: string; value: string }) {
  return (
    <div className="signal">
      {icon}
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

export default App;
