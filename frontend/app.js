/* =========================================================
   SENTINELOPS FRONTEND APPLICATION (LIVE API + EXPLICIT DEMO MODE)
========================================================= */

const state = {
    incidents: [],
    selectedIncident: null,
    timeline: [],
    evidence: [],
    diagnosis: null,
    recommendations: [],
    similarIncidents: [],
    counterfactuals: null,
    approvals: [],
    auditHistory: [],
    systemHealth: null,
    activeApproval: null,

    loading: false,
    error: null,
    demoMode: false,

    search: "",
    severity: "all",
    status: "all",
    evidenceSource: "all",
};

/* =========================================================
   HELPERS
========================================================= */

function escapeHTML(value) {
    if (value === null || value === undefined) {
        return "";
    }
    return String(value)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

function normalizeSeverity(severity) {
    return severity ? String(severity).toLowerCase() : "low";
}

function normalizeStatus(status) {
    return status ? String(status).toLowerCase() : "unknown";
}

function getIncidentTitle(incident) {
    return (
        incident.title ||
        incident.name ||
        incident.summary?.category ||
        incident.description ||
        "Kubernetes incident"
    );
}

function formatTimestamp(value) {
    if (!value) {
        return "Unknown time";
    }
    try {
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) {
            return String(value);
        }
        return date.toLocaleString();
    } catch {
        return String(value);
    }
}

function showBanner(message, type = "info") {
    const banner = document.getElementById("global-banner");
    if (!banner) return;
    if (!message) {
        banner.hidden = true;
        banner.textContent = "";
        banner.className = "global-banner";
        return;
    }
    banner.hidden = false;
    banner.className = `global-banner ${type}`;
    banner.innerHTML = `<span>${escapeHTML(message)}</span>`;
}

/* =========================================================
   LOADING / ERROR
========================================================= */

function setLoading(loading) {
    state.loading = loading;
    if (!loading) return;
    const detail = document.getElementById("incident-detail");
    if (detail) {
        detail.innerHTML = `
            <div class="empty-dashboard large">
                <strong>Loading incident intelligence...</strong>
                <span>Fetching timeline, correlated evidence, diagnosis, and RAG matches.</span>
            </div>
        `;
    }
}

function setError(error) {
    state.error = error;
    showBanner(`API Error: ${error}`, "error");
    const detail = document.getElementById("incident-detail");
    if (!detail) return;
    detail.innerHTML = `
        <div class="empty-dashboard large">
            <strong>Unable to load incident</strong>
            <span>${escapeHTML(error)}</span>
        </div>
    `;
}

/* =========================================================
   SUMMARY
========================================================= */

function renderSummary() {
    const total = state.incidents.length;
    const active = state.incidents.filter(
        (incident) => normalizeStatus(incident.status) === "active"
    ).length;
    const recommendations = state.recommendations.length;
    const evidence = state.evidence.length;

    const setEl = (id, text) => {
        const el = document.getElementById(id);
        if (el) el.textContent = text;
    };

    setEl("incident-count", total);
    setEl("active-count", active);
    setEl("recommendation-count", recommendations);
    setEl("evidence-count", evidence);
    setEl("sidebar-active-count", active);
    setEl("evidence-panel-count", `${evidence} ITEMS`);
    setEl("similar-count-chip", `${state.similarIncidents.length} MATCHES`);
}

/* =========================================================
   INCIDENT FILTERING & LIST
========================================================= */

function getFilteredIncidents() {
    return state.incidents.filter((incident) => {
        const severity = normalizeSeverity(incident.severity);
        const status = normalizeStatus(incident.status);
        const text = `
            ${incident.incident_id || ""}
            ${incident.title || ""}
            ${incident.namespace || ""}
            ${incident.resource || ""}
            ${incident.service || ""}
            ${incident.status || ""}
        `.toLowerCase();

        const matchesSearch =
            !state.search || text.includes(state.search.toLowerCase());
        const matchesSeverity =
            state.severity === "all" || severity === state.severity;
        const matchesStatus =
            state.status === "all" || status === state.status;

        return matchesSearch && matchesSeverity && matchesStatus;
    });
}

function renderIncidents() {
    const container = document.getElementById("incidents");
    if (!container) return;

    const incidents = getFilteredIncidents();
    if (incidents.length === 0) {
        container.innerHTML = `
            <div class="empty-dashboard">
                <strong>No incidents in queue</strong>
                <span>
                    Click "Scan &amp; Investigate" to collect live telemetry, or
                    enable Demo Mode explicitly to inspect sample scenarios.
                </span>
            </div>
        `;
        return;
    }

    container.innerHTML = incidents
        .map((incident) => {
            const severity = normalizeSeverity(incident.severity);
            const status = normalizeStatus(incident.status);
            const id = incident.incident_id || "UNKNOWN";
            const selected =
                state.selectedIncident && state.selectedIncident.incident_id === id;
            const originTag = incident.is_demo ? "DEMO" : "LIVE";

            return `
                <div class="incident ${selected ? "selected" : ""}" data-incident-id="${escapeHTML(id)}">
                    <div class="incident-id">
                        ${escapeHTML(id)} · ${escapeHTML(incident.namespace || "default")}
                    </div>
                    <div class="incident-title">
                        ${escapeHTML(getIncidentTitle(incident))}
                    </div>
                    <div class="incident-meta">
                        <span class="severity ${severity}">${severity.toUpperCase()}</span>
                        <span class="incident-status">${escapeHTML(status)} · ${originTag}</span>
                    </div>
                </div>
            `;
        })
        .join("");

    container.querySelectorAll(".incident").forEach((element) => {
        element.addEventListener("click", () => {
            selectIncident(element.dataset.incidentId);
        });
    });
}

/* =========================================================
   INCIDENT DETAIL
========================================================= */

function renderIncidentDetail() {
    const container = document.getElementById("incident-detail");
    const statusPill = document.getElementById("incident-status-pill");
    const originPill = document.getElementById("incident-origin-pill");
    if (!container) return;

    if (!state.selectedIncident) {
        if (statusPill) {
            statusPill.className = "status-pill neutral";
            statusPill.textContent = "NO INCIDENT";
        }
        if (originPill) {
            originPill.hidden = true;
        }
        return;
    }

    const incident = state.selectedIncident;
    const id = incident.incident_id || "UNKNOWN";
    const status = normalizeStatus(incident.status);
    const severity = normalizeSeverity(incident.severity);
    const verified = incident.verification && incident.verification.recovered;

    if (statusPill) {
        statusPill.className = `status-pill ${
            status === "active" ? "active" : status === "resolved" ? "resolved" : "neutral"
        }`;
        statusPill.textContent = status.toUpperCase();
    }

    if (originPill) {
        originPill.hidden = false;
        originPill.className = `origin-pill ${incident.is_demo ? "demo" : ""}`;
        originPill.textContent = incident.is_demo ? "DEMO DATA" : "LIVE RECORD";
    }

    const diagReady = Boolean(state.diagnosis && state.diagnosis.root_cause);
    const hasApprovedOrExec = state.approvals.some(
        (a) => a.incident_id === id && (a.status === "approved" || a.status === "executed")
    );

    container.innerHTML = `
        <div class="incident-header">
            <div>
                <h4>${escapeHTML(id)}</h4>
                <p>${escapeHTML(getIncidentTitle(incident))}</p>
            </div>
            <span class="severity ${severity}">${severity.toUpperCase()}</span>
        </div>

        <div class="incident-facts">
            <div class="fact">
                <div class="fact-label">Status</div>
                <div class="fact-value">${escapeHTML(status)}</div>
            </div>
            <div class="fact">
                <div class="fact-label">Namespace / Workload</div>
                <div class="fact-value">${escapeHTML(incident.namespace || "default")} / ${escapeHTML(incident.resource || "unknown")}</div>
            </div>
            <div class="fact">
                <div class="fact-label">Detected</div>
                <div class="fact-value">${escapeHTML(formatTimestamp(incident.started_at))}</div>
            </div>
            <div class="fact">
                <div class="fact-label">Evidence</div>
                <div class="fact-value">${state.evidence.length} correlated items</div>
            </div>
        </div>

        <div class="lifecycle">
            <div class="lifecycle-step completed">DETECTED</div>
            <div class="lifecycle-step ${state.evidence.length > 0 ? "completed" : "current"}">CORRELATED</div>
            <div class="lifecycle-step ${diagReady ? "completed" : "current"}">DIAGNOSED</div>
            <div class="lifecycle-step ${hasApprovedOrExec ? "completed" : diagReady ? "current" : ""}">REMEDIATION</div>
            <div class="lifecycle-step ${verified ? "completed" : ""}">VERIFIED</div>
        </div>
    `;
}

/* =========================================================
   TELEMETRY
========================================================= */

function renderTelemetry() {
    const incident = state.selectedIncident;
    const summary = (incident && incident.telemetry_summary) || {};

    updateTelemetryCard("cpu", summary.cpu, "%");
    updateTelemetryCard("memory", summary.memory, "%");
    updateTelemetryCard("error", summary.error_rate, "%");
    updateTelemetryCard("latency", summary.latency_ms, " ms");
}

function updateTelemetryCard(name, rawValue, unit) {
    const display = document.getElementById(`${name}-value`);
    const bar = document.getElementById(`${name}-bar`);
    const meta = document.getElementById(`${name}-meta`);

    if (rawValue === undefined || rawValue === null || Number.isNaN(Number(rawValue))) {
        if (display) display.textContent = "--";
        if (bar) bar.style.width = "0%";
        if (meta) meta.textContent = "No Prometheus metric sample";
        return;
    }

    const numeric = Number(rawValue);
    const scaled = unit === "%" && numeric <= 1 ? numeric * 100 : numeric;
    if (display) display.textContent = `${Math.round(scaled)}${unit}`;
    if (bar) bar.style.width = `${Math.min(100, Math.max(0, scaled))}%`;
    if (meta) meta.textContent = "Observed from Prometheus evidence";
}

/* =========================================================
   AI DIAGNOSIS
========================================================= */

function renderDiagnosis() {
    const container = document.getElementById("diagnosis-content");
    const badge = document.getElementById("diagnosis-provider-badge");
    if (!container) return;

    if (!state.selectedIncident || !state.diagnosis) {
        if (badge) badge.textContent = "GROUNDED AI";
        container.innerHTML = `
            <div class="ai-empty">
                <strong>Awaiting incident analysis</strong>
                <span>Select an incident to inspect evidence-grounded diagnosis.</span>
            </div>
        `;
        return;
    }

    const diag = state.diagnosis;
    if (badge) {
        badge.textContent = `${(diag.provider || "deterministic").toUpperCase()} · ${(diag.diagnosis_status || "unknown").toUpperCase()}`;
    }

    const conf = diag.confidence !== null && diag.confidence !== undefined
        ? Math.round(Math.min(100, Math.max(0, Number(diag.confidence) <= 1 ? Number(diag.confidence) * 100 : Number(diag.confidence))))
        : null;

    const evidenceBadges = (diag.evidence_ids || [])
        .map((eid) => `<span class="evidence-id-chip">${escapeHTML(eid)}</span>`)
        .join("");

    const uncertainties = (diag.uncertainties || [])
        .map((u) => `<li>${escapeHTML(u)}</li>`)
        .join("");

    const missing = (diag.missing_evidence || [])
        .map((m) => `<li>Missing: ${escapeHTML(m)}</li>`)
        .join("");

    container.innerHTML = `
        <div class="ai-diagnosis">
            <div class="diagnosis-label">EVIDENCE-GROUNDED ROOT CAUSE</div>
            <div class="diagnosis-title">${escapeHTML(diag.root_cause || diag.diagnosis || "Inconclusive")}</div>
            <p class="diagnosis-text">${escapeHTML(diag.explanation || "")}</p>

            ${conf !== null ? `
                <div class="confidence-row">
                    <span>CONFIDENCE (${escapeHTML(diag.diagnosis_status || "unknown")})</span>
                    <span class="confidence-value">${conf}%</span>
                </div>
                <div class="confidence-bar"><span style="width: ${conf}%"></span></div>
            ` : ""}

            ${evidenceBadges ? `<div class="evidence-badge-row">${evidenceBadges}</div>` : ""}

            ${(uncertainties || missing) ? `
                <ul class="diagnosis-meta-list">
                    ${uncertainties}
                    ${missing}
                </ul>
            ` : ""}
        </div>
    `;
}

/* =========================================================
   EVIDENCE EXPLORER & TIMELINE
========================================================= */

function renderEvidence() {
    const container = document.getElementById("evidence");
    if (!container) return;

    const filtered = state.evidenceSource === "all"
        ? state.evidence
        : state.evidence.filter((item) => normalizeStatus(item.source) === state.evidenceSource);

    if (filtered.length === 0) {
        container.innerHTML = `
            <div class="empty-dashboard">
                <strong>No matching evidence</strong>
                <span>${state.evidence.length === 0 ? "No evidence collected for this incident." : "Adjust source filter to view collected signals."}</span>
            </div>
        `;
        return;
    }

    container.innerHTML = filtered
        .map((item) => `
            <div class="evidence-item">
                <div class="evidence-source">
                    <span>${escapeHTML(item.source)} · ${escapeHTML(item.evidence_type)}</span>
                    <span>${escapeHTML(item.evidence_id)}</span>
                </div>
                <div class="evidence-title">${escapeHTML(item.resource || item.namespace || "cluster")}</div>
                <div class="evidence-description">${escapeHTML(item.description || JSON.stringify(item.data))}</div>
            </div>
        `)
        .join("");
}

function renderTimeline() {
    const container = document.getElementById("timeline");
    if (!container) return;

    if (state.timeline.length === 0) {
        container.innerHTML = `
            <div class="empty-dashboard">
                <strong>No timeline events</strong>
                <span>No chronological events correlated for this incident.</span>
            </div>
        `;
        return;
    }

    container.innerHTML = state.timeline
        .map((event) => `
            <div class="timeline-event">
                <div class="timeline-type">${escapeHTML(event.event_type || "event")} · ${escapeHTML(event.source)}</div>
                <div class="timeline-meta">${escapeHTML(formatTimestamp(event.timestamp))}</div>
                <div class="timeline-description">${escapeHTML(event.description || "")}</div>
                ${event.resource ? `<div class="timeline-meta">Resource: ${escapeHTML(event.resource)}</div>` : ""}
            </div>
        `)
        .join("");
}

/* =========================================================
   RAG SIMILAR INCIDENTS & RECOMMENDATIONS & COUNTERFACTUALS
========================================================= */

function renderSimilarIncidents() {
    const container = document.getElementById("similar-incidents");
    if (!container) return;

    if (state.similarIncidents.length === 0) {
        container.innerHTML = `
            <div class="empty-dashboard">
                <strong>No similar historical incidents</strong>
                <span>RAG retrieval returned no matching historical cases.</span>
            </div>
        `;
        return;
    }

    container.innerHTML = state.similarIncidents
        .map((item) => `
            <div class="recommendation">
                <div class="recommendation-number">SIMILARITY ${(Number(item.similarity_score || 0) * 100).toFixed(1)}%</div>
                <div class="recommendation-title">${escapeHTML(item.incident_id)}</div>
                <div class="recommendation-description">${escapeHTML(item.summary || "")}</div>
                <div class="recommendation-confidence">
                    Source: ${escapeHTML(item.source || "sentinelops")}
                    ${item.resolution_action ? ` · Resolution: ${escapeHTML(item.resolution_action)}` : ""}
                    ${item.outcome_status ? ` · Outcome: ${escapeHTML(item.outcome_status)}` : ""}
                </div>
            </div>
        `)
        .join("");
}

function renderRecommendations() {
    const container = document.getElementById("recommendations");
    if (!container) return;

    if (state.recommendations.length === 0) {
        container.innerHTML = `
            <div class="empty-dashboard">
                <strong>No response recommendations</strong>
                <span>Select or investigate an incident to compute ranked actions.</span>
            </div>
        `;
        return;
    }

    container.innerHTML = state.recommendations
        .map((rec, index) => `
            <div class="recommendation">
                <div class="recommendation-number">RANK #${index + 1} · ${(Number(rec.confidence || 0) * 100).toFixed(0)}% SCORE</div>
                <div class="recommendation-title">${escapeHTML(rec.action)}</div>
                <div class="recommendation-description">${escapeHTML(rec.rationale || "")}</div>
                <div class="recommendation-confidence">
                    Target: ${escapeHTML(rec.namespace || "default")}/${escapeHTML(rec.target || "")}
                    · Predicted: ${escapeHTML(rec.predicted_status || "unknown")}
                </div>
                <button class="secondary-button compact-btn recommendation-select-btn" data-rec-index="${index}" type="button">
                    Load into Remediation Console
                </button>
            </div>
        `)
        .join("");

    container.querySelectorAll(".recommendation-select-btn").forEach((btn) => {
        btn.addEventListener("click", () => {
            const rec = state.recommendations[Number(btn.dataset.recIndex)];
            if (!rec) return;
            const actionSelect = document.getElementById("remediation-action");
            const nsInput = document.getElementById("remediation-namespace");
            const resInput = document.getElementById("remediation-resource");
            const repInput = document.getElementById("remediation-replicas");
            if (actionSelect && rec.action_type) actionSelect.value = rec.action_type;
            if (nsInput && rec.namespace) nsInput.value = rec.namespace;
            if (resInput && rec.target) resInput.value = rec.target;
            if (repInput && rec.parameters && rec.parameters.replicas !== undefined) {
                repInput.value = rec.parameters.replicas;
            }
            configureActionControls();
            document.getElementById("section-remediation")?.scrollIntoView({ behavior: "smooth" });
        });
    });
}

function renderCounterfactuals(cfData) {
    const container = document.getElementById("counterfactual-results");
    if (!container) return;

    const evaluations = (cfData && cfData.evaluations) || [];
    if (evaluations.length === 0) {
        container.innerHTML = "";
        return;
    }

    container.innerHTML = evaluations
        .map((ev) => {
            const pred = ev.prediction || {};
            const act = pred.action || {};
            const isSelected = cfData.selected_action_type === act.action_type;
            return `
                <div class="recommendation" style="${isSelected ? "border-color: var(--cyan);" : ""}">
                    <div class="recommendation-number">
                        ${isSelected ? "TOP RANKED · " : ""}SCORE ${(Number(ev.decision_score || 0) * 100).toFixed(0)}%
                    </div>
                    <div class="recommendation-title">${escapeHTML(act.action_type || "action")}</div>
                    <div class="recommendation-description">${escapeHTML(pred.predicted_effect || "")}</div>
                    <div class="recommendation-confidence">
                        Status: ${escapeHTML(pred.predicted_status || "unknown")} · Confidence: ${(Number(pred.confidence || 0) * 100).toFixed(0)}%
                    </div>
                </div>
            `;
        })
        .join("");
}

/* =========================================================
   REMEDIATION & APPROVALS & AUDIT & HEALTH
========================================================= */

function getRemediationAction() {
    const actionType = document.getElementById("remediation-action").value;
    const namespace = document.getElementById("remediation-namespace").value.trim();
    const resourceName = document.getElementById("remediation-resource").value.trim();
    const replicasVal = document.getElementById("remediation-replicas")?.value;

    const parameters = {};
    if (actionType === "scale") {
        parameters.replicas = Number(replicasVal);
    } else if (actionType === "patch") {
        parameters.patch = {
            spec: {
                template: {
                    metadata: {
                        annotations: {
                            "sentinelops/patched-at": new Date().toISOString(),
                        },
                    },
                },
            },
        };
    }

    return {
        action_type: actionType,
        resource_type: "deployment",
        namespace,
        resource_name: resourceName,
        parameters,
    };
}

function showRemediationResult(message, success = true) {
    const result = document.getElementById("remediation-result");
    if (!result) return;
    result.hidden = false;
    result.textContent = message;
    result.style.padding = "10px 12px";
    result.style.marginTop = "12px";
    result.style.borderRadius = "8px";
    result.style.border = success
        ? "1px solid rgba(76, 221, 160, 0.35)"
        : "1px solid rgba(255, 101, 118, 0.45)";
    result.style.background = success ? "var(--green-soft)" : "var(--red-soft)";
    result.style.color = success ? "var(--green)" : "var(--red)";
}

function renderActiveApproval() {
    const summary = document.getElementById("active-approval-summary");
    const actionsRow = document.getElementById("active-approval-actions");
    if (!summary || !actionsRow) return;

    const approval = state.activeApproval;
    if (!approval) {
        summary.textContent = "None requested for current action.";
        actionsRow.hidden = true;
        return;
    }

    summary.innerHTML = `
        <strong>${escapeHTML(approval.request_id)}</strong> —
        Status: <span class="severity ${approval.status === "approved" ? "low" : approval.status === "rejected" ? "critical" : "medium"}">${escapeHTML(approval.status.toUpperCase())}</span><br>
        Action: ${escapeHTML(approval.action_type)} ${escapeHTML(approval.namespace)}/${escapeHTML(approval.resource_name)}<br>
        Expires: ${escapeHTML(formatTimestamp(approval.expires_at))}
    `;
    actionsRow.hidden = approval.status !== "pending";
}

function renderApprovals() {
    const container = document.getElementById("approvals-list");
    if (!container) return;

    if (state.approvals.length === 0) {
        container.innerHTML = `
            <div class="empty-dashboard">
                <strong>No approval requests</strong>
                <span>Request approval before executing remediation.</span>
            </div>
        `;
        return;
    }

    container.innerHTML = state.approvals
        .map((apr) => `
            <div class="evidence-item">
                <div class="evidence-source">
                    <span>${escapeHTML(apr.request_id)}</span>
                    <span>${escapeHTML(apr.status.toUpperCase())}</span>
                </div>
                <div class="evidence-title">${escapeHTML(apr.action_type)} · ${escapeHTML(apr.namespace)}/${escapeHTML(apr.resource_name)}</div>
                <div class="evidence-description">
                    Requested by ${escapeHTML(apr.requested_by)} · Expires ${escapeHTML(formatTimestamp(apr.expires_at))}
                    ${apr.decided_by ? ` · Decided by ${escapeHTML(apr.decided_by)}` : ""}
                </div>
            </div>
        `)
        .join("");
}

function renderAuditHistory() {
    const container = document.getElementById("audit-history");
    if (!container) return;

    if (state.auditHistory.length === 0) {
        container.innerHTML = `
            <div class="empty-dashboard">
                <strong>No audit entries yet</strong>
                <span>All dry-runs, policy checks, and executions are logged persistently.</span>
            </div>
        `;
        return;
    }

    container.innerHTML = [...state.auditHistory]
        .reverse()
        .map((entry) => `
            <div class="evidence-item">
                <div class="evidence-source">
                    <span>${escapeHTML(entry.action.toUpperCase())} · ${entry.success ? "SUCCESS" : "FAILED"}</span>
                    <span>${escapeHTML(entry.approval)}</span>
                </div>
                <div class="evidence-title">${escapeHTML(entry.target)}</div>
                <div class="evidence-description">
                    By ${escapeHTML(entry.requester)} at ${escapeHTML(formatTimestamp(entry.timestamp))}
                    ${entry.error ? ` — ${escapeHTML(entry.error)}` : ""}
                </div>
            </div>
        `)
        .join("");
}

function renderSystemHealth() {
    const container = document.getElementById("system-health-grid");
    const topDot = document.getElementById("topbar-status-dot");
    const topText = document.getElementById("topbar-status-text");
    const heroDot = document.getElementById("hero-status-dot");
    const heroVal = document.getElementById("hero-status-value");
    const heroMeta = document.getElementById("hero-status-meta");
    const sideDot = document.getElementById("sidebar-status-dot");
    const sideTitle = document.getElementById("sidebar-cluster-title");
    const sideSub = document.getElementById("sidebar-cluster-subtitle");

    const health = state.systemHealth;
    if (!health) {
        if (topDot) topDot.className = "status-dot offline";
        if (topText) topText.textContent = "API UNREACHABLE";
        if (heroDot) heroDot.className = "status-dot offline";
        if (heroVal) heroVal.textContent = "Disconnected";
        if (heroMeta) heroMeta.textContent = "Backend API did not respond";
        if (sideDot) sideDot.className = "status-dot offline";
        if (sideTitle) sideTitle.textContent = "Backend Offline";
        if (sideSub) sideSub.textContent = "Check API server";
        if (container) {
            container.innerHTML = `<div class="empty-dashboard"><strong>Backend API unavailable</strong><span>Start FastAPI server to view live system diagnostics.</span></div>`;
        }
        return;
    }

    const integrations = health.integrations || {};
    const k8sOk = Boolean(integrations.kubernetes && integrations.kubernetes.available);
    const anyTelemetryOk = Object.values(integrations).some((i) => i && i.available);

    const statusClass = k8sOk ? "online" : "degraded";
    if (topDot) topDot.className = `status-dot ${statusClass}`;
    if (topText) topText.textContent = k8sOk ? "CLUSTER CONNECTED" : "DEGRADED (NO CLUSTER)";
    if (heroDot) heroDot.className = `status-dot ${statusClass}`;
    if (heroVal) heroVal.textContent = k8sOk ? "Operational" : "Degraded Mode";
    if (heroMeta) {
        heroMeta.textContent = anyTelemetryOk
            ? "Live integrations active"
            : "API online · external telemetry unreachable";
    }
    if (sideDot) sideDot.className = `status-dot ${statusClass}`;
    if (sideTitle) sideTitle.textContent = k8sOk ? "Cluster Online" : "Cluster Unavailable";
    if (sideSub) sideSub.textContent = `${health.database?.incident_count ?? 0} incidents · ${health.embeddings?.indexed_count ?? 0} RAG vectors`;

    if (!container) return;

    const cards = [
        { name: "Kubernetes", info: integrations.kubernetes },
        { name: "Prometheus", info: integrations.prometheus },
        { name: "Grafana Loki", info: integrations.loki },
        { name: "Jaeger Tracing", info: integrations.jaeger },
        {
            name: `LLM (${health.llm?.provider || "mock"})`,
            info: {
                available: Boolean(health.llm?.configured),
                error: health.llm?.mode === "mock" ? "No external key configured; using deterministic mock provider" : null,
                mode: health.llm?.model,
            },
        },
        {
            name: "SQLite & RAG Vector Store",
            info: {
                available: true,
                mode: `${health.database?.incident_count ?? 0} incidents, ${health.embeddings?.indexed_count ?? 0} vectors (${health.embeddings?.provider})`,
            },
        },
    ];

    container.innerHTML = cards
        .map((c) => {
            const avail = Boolean(c.info && c.info.available);
            const label = avail ? "AVAILABLE" : "UNAVAILABLE";
            const cls = avail ? "low" : "critical";
            const detail = c.info?.error || c.info?.mode || c.info?.endpoint || (avail ? "Connected" : "Not reachable");
            return `
                <div class="health-card">
                    <div class="health-card-header">
                        <span>${escapeHTML(c.name)}</span>
                        <span class="severity ${cls}">${label}</span>
                    </div>
                    <div class="health-card-detail">${escapeHTML(detail)}</div>
                </div>
            `;
        })
        .join("");
}

/* =========================================================
   ASYNC DATA FLOWS
========================================================= */

async function loadIncidents() {
    try {
        const records = await window.SentinelAPI.listIncidents();
        state.incidents = Array.isArray(records) ? records : [];
        renderSummary();
        renderIncidents();
        if (state.incidents.length > 0 && !state.selectedIncident) {
            await selectIncident(state.incidents[0].incident_id);
        }
    } catch (error) {
        showBanner(`Failed to fetch incidents: ${error.message}`, "error");
        renderIncidents();
    }
}

async function selectIncident(incidentId) {
    try {
        setLoading(true);
        const [
            loadedIncident,
            timeline,
            evidence,
            diagnosis,
            recommendations,
            similar,
            approvals,
        ] = await Promise.all([
            getIncident(incidentId),
            getTimeline(incidentId),
            getEvidence(incidentId),
            window.SentinelAPI.getDiagnosis(incidentId),
            getRecommendations(incidentId),
            window.SentinelAPI.getSimilarIncidents(incidentId),
            window.SentinelAPI.listApprovals(incidentId),
        ]);

        state.selectedIncident = loadedIncident;
        state.timeline = Array.isArray(timeline) ? timeline : [];
        state.evidence = Array.isArray(evidence) ? evidence : [];
        state.diagnosis = diagnosis || null;
        state.recommendations = Array.isArray(recommendations) ? recommendations : [];
        state.similarIncidents = Array.isArray(similar) ? similar : [];
        state.approvals = Array.isArray(approvals) ? approvals : [];
        state.error = null;

        // Pre-fill remediation target from selected incident
        const nsInput = document.getElementById("remediation-namespace");
        const resInput = document.getElementById("remediation-resource");
        if (nsInput && loadedIncident.namespace) nsInput.value = loadedIncident.namespace;
        if (resInput && loadedIncident.resource) resInput.value = loadedIncident.resource;

        renderSummary();
        renderIncidents();
        renderIncidentDetail();
        renderTimeline();
        renderEvidence();
        renderDiagnosis();
        renderSimilarIncidents();
        renderRecommendations();
        renderTelemetry();
        renderApprovals();
        if (loadedIncident.counterfactuals) {
            renderCounterfactuals(loadedIncident.counterfactuals);
        }
    } catch (error) {
        setError(error.message || "Unable to load incident data.");
    } finally {
        state.loading = false;
    }
}

async function handleInvestigateSubmit(event) {
    event.preventDefault();
    const btn = document.getElementById("investigate-button");
    const namespace = document.getElementById("investigate-namespace").value.trim() || null;
    const service = document.getElementById("investigate-service").value.trim() || null;
    const title = document.getElementById("investigate-title").value.trim() || null;

    if (btn) {
        btn.disabled = true;
        btn.textContent = "Investigating...";
    }

    try {
        showBanner("Collecting live telemetry and running root-cause investigation...", "info");
        const created = await window.SentinelAPI.investigateIncident({
            namespace,
            service,
            pod: service,
            title,
        });
        showBanner(`Investigation ${created.incident_id} recorded (${created.data_origin.toUpperCase()}).`, "info");
        await loadIncidents();
        await selectIncident(created.incident_id);
        await refreshSystemHealth();
    } catch (error) {
        showBanner(`Investigation failed: ${error.message}`, "error");
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = "Scan & Investigate";
        }
    }
}

async function runDryRun() {
    try {
        const action = getRemediationAction();
        if (!action.resource_name) {
            showRemediationResult("Please enter a target Kubernetes resource name.", false);
            return;
        }
        const result = await dryRunRemediation(action);
        const guidance = result.details?.rollback_guidance ? ` | Rollback: ${result.details.rollback_guidance}` : "";
        showRemediationResult(
            `DRY-RUN ${result.success ? "PASSED" : "FAILED"}: ${result.message}${guidance}`,
            Boolean(result.success)
        );
        await refreshAuditHistory();
    } catch (error) {
        showRemediationResult(`Dry run failed: ${error.message}`, false);
    }
}

async function requestApproval() {
    try {
        const action = getRemediationAction();
        if (!action.resource_name) {
            showRemediationResult("Please enter a target Kubernetes resource name.", false);
            return;
        }
        const reason = document.getElementById("remediation-reason").value.trim() || "Operator remediation request";
        const approval = await window.SentinelAPI.createApprovalRequest({
            incident_id: state.selectedIncident ? state.selectedIncident.incident_id : null,
            ...action,
            requested_by: "operator-ui",
            reason,
        });
        state.activeApproval = approval;
        renderActiveApproval();
        await refreshApprovals();
        showRemediationResult(
            `Approval request ${approval.request_id} created (status: ${approval.status}). Approve it before execution.`,
            true
        );
    } catch (error) {
        showRemediationResult(`Approval request rejected: ${error.message}`, false);
    }
}

async function decideActiveApproval(decision) {
    if (!state.activeApproval) return;
    try {
        const reason = document.getElementById("remediation-reason").value.trim() || `Operator ${decision}`;
        const updated = await window.SentinelAPI.decideApproval(state.activeApproval.request_id, {
            decision,
            decided_by: "operator-ui",
            reason,
        });
        state.activeApproval = updated;
        renderActiveApproval();
        await refreshApprovals();
        showRemediationResult(
            `Approval ${updated.request_id} marked ${updated.status.toUpperCase()}.`,
            updated.status === "approved"
        );
    } catch (error) {
        showRemediationResult(`Approval decision failed: ${error.message}`, false);
    }
}

async function executeAction() {
    try {
        const action = getRemediationAction();
        if (!action.resource_name) {
            showRemediationResult("Please enter a target Kubernetes resource name.", false);
            return;
        }
        if (!state.activeApproval || state.activeApproval.status !== "approved") {
            showRemediationResult(
                "Execution blocked: an APPROVED human approval request is required first.",
                false
            );
            return;
        }
        if (!window.confirm(`Execute ${action.action_type} on ${action.namespace}/${action.resource_name} using approval ${state.activeApproval.request_id}?`)) {
            return;
        }
        const result = await executeRemediation({
            ...action,
            approval_id: state.activeApproval.request_id,
            requester: "operator-ui",
            idempotency_key: `ui-${state.activeApproval.request_id}`,
        });
        const msg = result.success
            ? `EXECUTED: ${result.message}${result.rollback_guidance ? ` | Rollback: ${result.rollback_guidance}` : ""}`
            : `EXECUTION FAILED: ${result.message}`;
        showRemediationResult(msg, Boolean(result.success));
        await refreshApprovals();
        await refreshAuditHistory();
        if (state.selectedIncident) {
            await selectIncident(state.selectedIncident.incident_id);
        }
    } catch (error) {
        showRemediationResult(`Remediation failed: ${error.message}`, false);
        await refreshAuditHistory();
    }
}

async function handleCounterfactualClick() {
    if (!state.selectedIncident) {
        showBanner("Select an incident first to run counterfactual simulation.", "error");
        return;
    }
    try {
        const result = await window.SentinelAPI.runCounterfactual(
            state.selectedIncident.incident_id
        );
        state.counterfactuals = result;
        renderCounterfactuals(result);
    } catch (error) {
        showBanner(`Counterfactual simulation failed: ${error.message}`, "error");
    }
}

async function toggleDemoMode() {
    const btn = document.getElementById("demo-mode-toggle");
    if (!state.demoMode) {
        try {
            const loaded = await window.SentinelAPI.loadDemoIncidents();
            state.demoMode = true;
            if (btn) btn.textContent = "Demo Mode: ON";
            const envPill = document.getElementById("environment-pill");
            if (envPill) envPill.textContent = "DEMO DATA LOADED";
            showBanner(
                `DEMO MODE ACTIVE: Loaded ${loaded.length} clearly labeled demo incident(s). Remediation execution still requires real Kubernetes cluster connectivity.`,
                "demo"
            );
            await loadIncidents();
            if (loaded.length > 0) {
                await selectIncident(loaded[0].incident_id);
            }
        } catch (error) {
            showBanner(`Unable to enable demo mode: ${error.message}`, "error");
        }
    } else {
        state.demoMode = false;
        if (btn) btn.textContent = "Demo Mode: OFF";
        const envPill = document.getElementById("environment-pill");
        if (envPill) envPill.textContent = "PRODUCTION API";
        showBanner("", "info");
    }
}

async function refreshApprovals() {
    try {
        const items = await window.SentinelAPI.listApprovals(
            state.selectedIncident ? state.selectedIncident.incident_id : null
        );
        state.approvals = Array.isArray(items) ? items : [];
        renderApprovals();
    } catch {
        // Keep existing UI state if refresh fails
    }
}

async function refreshAuditHistory() {
    try {
        const items = await window.SentinelAPI.getRemediationHistory();
        state.auditHistory = Array.isArray(items) ? items : [];
        renderAuditHistory();
    } catch {
        // Keep existing UI state if refresh fails
    }
}

async function refreshSystemHealth() {
    try {
        state.systemHealth = await window.SentinelAPI.getSystemHealth();
    } catch {
        state.systemHealth = null;
    }
    renderSystemHealth();
}

/* =========================================================
   CONTROLS & NAVIGATION
========================================================= */

function configureActionControls() {
    const actionEl = document.getElementById("remediation-action");
    const replicaGroup = document.getElementById("replica-group");
    const replicaInput = document.getElementById("remediation-replicas");
    if (!actionEl || !replicaInput) return;
    const isScale = actionEl.value === "scale";
    replicaInput.disabled = !isScale;
    if (replicaGroup) {
        replicaGroup.style.opacity = isScale ? "1" : "0.45";
    }
}

function updateClock() {
    const timeEl = document.getElementById("current-time");
    const dateEl = document.getElementById("current-date");
    const now = new Date();
    if (timeEl) {
        timeEl.textContent = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    }
    if (dateEl) {
        dateEl.textContent = now.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
    }
}

function setupNavigation() {
    const sidebar = document.getElementById("sidebar");
    const overlay = document.getElementById("mobile-overlay");
    const toggleSidebar = (open) => {
        sidebar?.classList.toggle("open", open);
        overlay?.classList.toggle("visible", open);
    };

    document.getElementById("mobile-menu-btn")?.addEventListener("click", () => toggleSidebar(true));
    overlay?.addEventListener("click", () => toggleSidebar(false));

    document.querySelectorAll(".nav-item").forEach((item) => {
        item.addEventListener("click", () => {
            document.querySelectorAll(".nav-item").forEach((n) => n.classList.remove("active"));
            item.classList.add("active");
            const targetId = item.dataset.target;
            if (targetId) {
                document.getElementById(targetId)?.scrollIntoView({ behavior: "smooth", block: "start" });
            }
            toggleSidebar(false);
        });
    });
}

function setupEventListeners() {
    document.getElementById("investigate-form")?.addEventListener("submit", handleInvestigateSubmit);
    document.getElementById("refresh-incidents-button")?.addEventListener("click", loadIncidents);
    document.getElementById("demo-mode-toggle")?.addEventListener("click", toggleDemoMode);
    document.getElementById("counterfactual-button")?.addEventListener("click", handleCounterfactualClick);

    document.getElementById("dry-run-button")?.addEventListener("click", runDryRun);
    document.getElementById("request-approval-button")?.addEventListener("click", requestApproval);
    document.getElementById("approve-request-button")?.addEventListener("click", () => decideActiveApproval("approved"));
    document.getElementById("reject-request-button")?.addEventListener("click", () => decideActiveApproval("rejected"));
    document.getElementById("execute-button")?.addEventListener("click", executeAction);
    document.getElementById("remediation-action")?.addEventListener("change", configureActionControls);

    document.getElementById("refresh-approvals-button")?.addEventListener("click", refreshApprovals);
    document.getElementById("refresh-audit-button")?.addEventListener("click", refreshAuditHistory);
    document.getElementById("refresh-health-button")?.addEventListener("click", refreshSystemHealth);

    document.getElementById("incident-search")?.addEventListener("input", (e) => {
        state.search = e.target.value;
        renderIncidents();
    });
    document.getElementById("severity-filter")?.addEventListener("change", (e) => {
        state.severity = e.target.value;
        renderIncidents();
    });
    document.getElementById("status-filter")?.addEventListener("change", (e) => {
        state.status = e.target.value;
        renderIncidents();
    });
    document.getElementById("evidence-source-filter")?.addEventListener("change", (e) => {
        state.evidenceSource = e.target.value;
        renderEvidence();
    });
}

async function initialize() {
    updateClock();
    setInterval(updateClock, 30000);
    setupNavigation();
    setupEventListeners();
    configureActionControls();
    renderSummary();
    renderActiveApproval();

    await Promise.all([
        refreshSystemHealth(),
        loadIncidents(),
        refreshApprovals(),
        refreshAuditHistory(),
    ]);
}

initialize();
