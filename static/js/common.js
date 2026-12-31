/**
 * Shared client utilities, navigation shell, and pipeline actions for Jobseeker.
 */

(function ensureFavicon() {
  if (!document.querySelector('link[rel="icon"]')) {
    const link = document.createElement("link");
    link.rel = "icon";
    link.type = "image/png";
    link.href = "/static/img/ironman-logo.png";
    document.head.appendChild(link);
  }
})();

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(message, type = "info") {
  let container = document.getElementById("toastContainer");
  if (!container) {
    container = document.createElement("div");
    container.id = "toastContainer";
    container.className = "toast-container";
    document.body.appendChild(container);
  }
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.textContent = message;
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = "0";
    toast.style.transition = "opacity 200ms ease";
    setTimeout(() => toast.remove(), 220);
  }, 3600);
}

function toggleSidebar(force) {
  const sidebar = document.getElementById("sidebar");
  const backdrop = document.getElementById("sidebarBackdrop");
  if (!sidebar || !backdrop) return;
  const open = typeof force === "boolean" ? force : !sidebar.classList.contains("open");
  sidebar.classList.toggle("open", open);
  backdrop.classList.toggle("open", open);
}

function renderSidebar(activePage) {
  const navItems = [
    {
      id: "overview",
      href: "/",
      label: "Overview",
      icon: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>`
    },
    {
      id: "jobs",
      href: "/jobs",
      label: "Job Inventory",
      badgeId: "navJobsBadge",
      icon: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 7V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2"/></svg>`
    },
    {
      id: "agent",
      href: "/agent",
      label: "AI Search Agent",
      icon: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/><path d="M19 17l.9 2.1L22 20l-2.1.9L19 23l-.9-2.1L16 20l2.1-.9L19 17z"/></svg>`
    },
    {
      id: "queries",
      href: "/queries",
      label: "Query Builder",
      icon: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 6h16M4 12h10M4 18h14"/><circle cx="18" cy="12" r="2"/></svg>`
    }
  ];

  const html = `
    <div class="brand">
      <div class="brand-mark">
        <img src="/static/img/ironman-logo.png" alt="Jobseeker Logo" />
      </div>
      <div class="brand-text">
        <h1>Jobseeker</h1>
        <span>AI Opportunity Studio</span>
      </div>
    </div>
    <nav class="nav-section">
      <div class="nav-label">Workspace</div>
      ${navItems.map(item => `
        <a class="nav-link ${activePage === item.id ? "active" : ""}" href="${item.href}">
          ${item.icon}
          <span>${item.label}</span>
          ${item.badgeId ? `<span class="nav-badge" id="${item.badgeId}">—</span>` : ""}
        </a>
      `).join("")}
    </nav>
    <div class="sidebar-footer">
      <div class="sidebar-footer-title">Pipeline Sync</div>
      <button class="btn btn-primary btn-block btn-sm" id="globalRunBtn" onclick="runPipelineGlobal(false)">
        Fetch &amp; Sort Jobs
      </button>
      <button class="btn btn-secondary btn-block btn-sm" id="globalResortBtn" onclick="runPipelineGlobal(true)">
        Re-sort Existing
      </button>
    </div>
  `;

  const sidebar = document.getElementById("sidebar");
  if (sidebar) sidebar.innerHTML = html;
  refreshNavBadge();
}

async function refreshNavBadge() {
  try {
    const res = await fetch("/api/jobs");
    if (!res.ok) return;
    const data = await res.json();
    const badge = document.getElementById("navJobsBadge");
    if (badge) badge.textContent = data.pending_count ?? data.total ?? 0;
  } catch {
    // Ignore transient fetch errors on nav badge
  }
}

async function runPipelineGlobal(skipFetch) {
  const runBtn = document.getElementById("globalRunBtn");
  const resortBtn = document.getElementById("globalResortBtn");
  if (runBtn) runBtn.disabled = true;
  if (resortBtn) resortBtn.disabled = true;

  showToast(
    skipFetch ? "Re-sorting saved jobs..." : "Fetching & sorting new jobs...",
    "info"
  );

  try {
    const res = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ skip_fetch: skipFetch }),
    });
    const data = await res.json();
    showToast(
      `Sync complete — Fetched: ${data.fetched}, New: ${data.saved_new}, Classified: ${data.classified}.`,
      "success"
    );
    await refreshNavBadge();
    if (typeof window.onPipelineComplete === "function") {
      await window.onPipelineComplete(data);
    }
  } catch (err) {
    showToast("Pipeline error: " + err.message, "error");
  } finally {
    if (runBtn) runBtn.disabled = false;
    if (resortBtn) resortBtn.disabled = false;
  }
}

function renderHrContactHtml(job) {
  const status = job.hr_status;
  if (!status && !job.applied) return "";

  if (status === "verified" && job.hr_linkedin_url) {
    const confLabel =
      job.hr_confidence_level === "potential_lead" ? "Potential Lead" : "Confirmed Contact";
    const emailChip = job.hr_work_email
      ? `<span class="chip chip-accent" title="Explicitly published recruiting email">${escapeHtml(job.hr_work_email)}</span>`
      : "";
    const siteLink = job.hr_company_website
      ? `<a class="btn btn-secondary btn-sm" href="${escapeHtml(job.hr_company_website)}" target="_blank" rel="noopener">Site ↗</a>`
      : "";
    return `
      <div class="hr-contact-bar verified">
        <div class="hr-contact-info">
          <span class="hr-status-tag">${confLabel}</span>
          <span><b>${escapeHtml(job.hr_contact_name)}</b></span>
          <span>· ${escapeHtml(job.hr_contact_title)}</span>
          <span style="color: var(--text-muted);">(${escapeHtml(job.hr_contact_company)})</span>
          ${emailChip}
        </div>
        <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
          ${siteLink}
          <a class="btn btn-primary btn-sm" href="${escapeHtml(job.hr_linkedin_url)}" target="_blank" rel="noopener">
            LinkedIn Profile ↗
          </a>
        </div>
      </div>
    `;
  }

  if (status === "pending") {
    return `
      <div class="hr-contact-bar pending">
        <div class="hr-contact-info">
          <span class="hr-status-tag">HR Pending</span>
          <span>Running 5-stage HR discovery pipeline...</span>
        </div>
      </div>
    `;
  }

  if (status === "needs_review") {
    const siteLink = job.hr_company_website
      ? `<a class="btn btn-secondary btn-sm" href="${escapeHtml(job.hr_company_website)}" target="_blank" rel="noopener">Company Site ↗</a>`
      : "";
    const retryBtn =
      typeof window.retryHrSearch === "function"
        ? `<button class="btn btn-secondary btn-sm" onclick="retryHrSearch(${job.id})">Retry Search</button>`
        : "";
    return `
      <div class="hr-contact-bar needs_review">
        <div class="hr-contact-info">
          <span class="hr-status-tag">Needs Review</span>
          <span>${escapeHtml(job.hr_reason || "No reliable HR contact match found.")}</span>
        </div>
        <div style="display: flex; gap: 8px; align-items: center;">
          ${siteLink}
          ${retryBtn}
        </div>
      </div>
    `;
  }

  if (status === "failed") {
    const retryBtn =
      typeof window.retryHrSearch === "function"
        ? `<button class="btn btn-secondary btn-sm" onclick="retryHrSearch(${job.id})">Retry Search</button>`
        : "";
    return `
      <div class="hr-contact-bar failed">
        <div class="hr-contact-info">
          <span class="hr-status-tag">Failed</span>
          <span>${escapeHtml(job.hr_reason || "HR contact search failed.")}</span>
        </div>
        ${retryBtn}
      </div>
    `;
  }

  return "";
}

function renderJobCardHtml(job, roleName) {
  const isApplied = Boolean(job.applied);
  const score = Number(job.relevance_score ?? 0);
  const scoreClass = score >= 70 ? "" : "mid";
  return `
    <article class="job-card ${isApplied ? "applied" : ""}" data-job-id="${job.id}">
      <div class="job-main">
        <div class="job-title">${escapeHtml(job.title)}</div>
        <div class="job-meta">
          <span class="job-company">${escapeHtml(job.company || "Unknown Company")}</span>
          <span>•</span>
          <span>${escapeHtml(job.location || "India")}</span>
          <span>•</span>
          <span class="chip">${escapeHtml(job.source || "web")}</span>
          <span class="chip chip-accent">${escapeHtml(roleName || job.role_category || "Other")}</span>
        </div>
        ${job.summary ? `<div class="job-summary">${escapeHtml(job.summary)}</div>` : ""}
        ${renderHrContactHtml(job)}
      </div>
      <div class="job-actions">
        <span class="score-pill ${scoreClass}">Score ${score}</span>
        <div class="job-btn-row">
          <label class="applied-toggle">
            <input type="checkbox" ${isApplied ? "checked" : ""} onchange="handleToggleApplied(${job.id}, this.checked)" />
            <span>${isApplied ? "Applied" : "Mark Applied"}</span>
          </label>
          <a class="btn btn-secondary btn-sm" href="${escapeHtml(job.url)}" target="_blank" rel="noopener">Apply ↗</a>
          <button class="btn btn-danger btn-sm" onclick="handleRemoveJob(${job.id})" title="Remove from inventory">Remove</button>
        </div>
      </div>
    </article>
  `;
}
