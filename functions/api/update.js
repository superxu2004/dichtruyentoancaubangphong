const REPO = "superxu2004/dichtruyentoancaubangphong";
const WF = "auto_translate.yml";

async function gh(path, token, opts = {}) {
  return fetch(`https://api.github.com/repos/${REPO}${path}`, {
    ...opts,
    headers: {
      "Authorization": `Bearer ${token}`,
      "Accept": "application/vnd.github+json",
      "User-Agent": "Novel543-Web",
      "X-GitHub-Api-Version": "2022-11-28",
      ...(opts.headers || {}),
    },
  });
}

function out(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" },
  });
}

export async function onRequestPost({ env }) {
  if (!env.GH_TOKEN) return out({ state: "error", msg: "Chưa gắn GH_TOKEN trên Cloudflare Pages." }, 500);
  const r = await gh(`/actions/workflows/${WF}/runs?per_page=1`, env.GH_TOKEN);
  if (!r.ok) return out({ state: "error", msg: "Không kết nối được GitHub Actions (kiểm tra GH_TOKEN)." }, 500);
  const latest = ((await r.json()).workflow_runs || [])[0];

  if (latest && (latest.status === "in_progress" || latest.status === "queued")) {
    return out({ state: "running", run_id: latest.id, msg: "⏳ Hệ thống đang chạy kiểm tra/dịch, đang theo dõi tiến độ..." });
  }
  const trig = await gh(`/actions/workflows/${WF}/dispatches`, env.GH_TOKEN, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ref: "main", inputs: { limit: "60" } }),
  });
  if (!trig.ok) return out({ state: "error", msg: "Không kích hoạt được bot (cần quyền Actions: Read and write)." }, 500);
  return out({ state: "started", prev_id: latest ? latest.id : 0, msg: "🔍 Đã gửi yêu cầu! Đang khởi động bộ kiểm tra chương mới..." });
}

export async function onRequestGet({ request, env }) {
  if (!env.GH_TOKEN) return out({ state: "error", msg: "Chưa gắn GH_TOKEN." }, 500);
  const sp = new URL(request.url).searchParams;
  const runId = sp.get("run_id");
  const prevId = sp.get("prev_id") || "0";

  let run = null;
  if (runId) {
    const r = await gh(`/actions/runs/${runId}`, env.GH_TOKEN);
    if (r.ok) run = await r.json();
  } else {
    const r = await gh(`/actions/workflows/${WF}/runs?per_page=1`, env.GH_TOKEN);
    if (r.ok) run = ((await r.json()).workflow_runs || [])[0];
    if (!run || String(run.id) === prevId) {
      return out({ state: "checking", msg: "⏳ Đang khởi động bộ kiểm tra..." });
    }
  }
  if (!run) return out({ state: "error", msg: "Không đọc được trạng thái lượt chạy." }, 500);

  const jr = await gh(`/actions/runs/${run.id}/jobs`, env.GH_TOKEN);
  const steps = jr.ok ? ((await jr.json()).jobs || [])[0]?.steps || [] : [];
  const trStep = steps.find((s) => s.name === "Translate and build");

  if (run.status === "completed") {
    if (trStep && trStep.conclusion === "skipped") return out({ state: "none", run_id: run.id, msg: "📭 Nay chưa có chương mới!" });
    if (run.conclusion === "success") return out({ state: "done", run_id: run.id, msg: "✅ Đã dịch xong chương mới! Chờ khoảng 30 giây rồi bấm F5 để đọc." });
    return out({ state: "error", run_id: run.id, msg: "⚠️ Quá trình kiểm tra gặp lỗi, xem chi tiết tại tab Actions." });
  }
  if (trStep && trStep.status === "in_progress") {
    return out({ state: "translating", run_id: run.id, msg: "📖 Phát hiện có chương mới! Hệ thống đang dịch, vui lòng đợi..." });
  }
  return out({ state: "checking", run_id: run.id, msg: "🔍 Đang kiểm tra nguồn truyện xem có chương mới không..." });
}