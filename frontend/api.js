const API_BASE_URL = window.SENTINELOPS_API_BASE_URL || "/api/v1";
const DEFAULT_TIMEOUT_MS = 15000;

class APIRequestError extends Error {
    constructor(message, { status = 0, code = "network_error", requestId = null } = {}) {
        super(message);
        this.name = "APIRequestError";
        this.status = status;
        this.code = code;
        this.requestId = requestId;
    }
}

async function request(path, options = {}) {
    const controller = new AbortController();
    const timeoutMs = options.timeoutMs || DEFAULT_TIMEOUT_MS;
    const timer = setTimeout(() => controller.abort(), timeoutMs);

    let response;
    try {
        response = await fetch(`${API_BASE_URL}${path}`, {
            method: options.method || "GET",
            headers: {
                "Content-Type": "application/json",
                ...(options.headers || {}),
            },
            body: options.body,
            signal: controller.signal,
        });
    } catch (err) {
        clearTimeout(timer);
        if (err && err.name === "AbortError") {
            throw new APIRequestError(
                `Request timed out after ${Math.round(timeoutMs / 1000)}s.`,
                { status: 504, code: "timeout" }
            );
        }
        throw new APIRequestError(
            "Unable to reach SentinelOps backend API.",
            { status: 0, code: "network_error" }
        );
    } finally {
        clearTimeout(timer);
    }

    const contentType = response.headers.get("content-type") || "";
    const requestId = response.headers.get("X-Request-ID");
    let body = null;

    if (contentType.includes("application/json")) {
        try {
            body = await response.json();
        } catch {
            throw new APIRequestError(
                `Backend returned malformed JSON (HTTP ${response.status}).`,
                { status: response.status, code: "malformed_response", requestId }
            );
        }
    } else {
        const text = await response.text();
        if (!response.ok) {
            throw new APIRequestError(
                text || `API returned HTTP ${response.status}.`,
                { status: response.status, code: "http_error", requestId }
            );
        }
        return text;
    }

    if (!response.ok) {
        const message =
            (body && (body.message || body.detail)) ||
            `API request failed with HTTP ${response.status}.`;
        throw new APIRequestError(message, {
            status: response.status,
            code: (body && body.error) || `http_${response.status}`,
            requestId: (body && body.request_id) || requestId,
        });
    }

    return body;
}

async function getSystemHealth() {
    return request("/system/health");
}

async function listIncidents(params = {}) {
    const query = new URLSearchParams();
    if (params.severity && params.severity !== "all") {
        query.set("severity", params.severity);
    }
    if (params.status && params.status !== "all") {
        query.set("status", params.status);
    }
    if (params.search) {
        query.set("search", params.search);
    }
    const qs = query.toString();
    return request(qs ? `/incidents?${qs}` : "/incidents");
}

async function investigateIncident(payload = {}) {
    return request("/incidents/investigate", {
        method: "POST",
        body: JSON.stringify(payload),
        timeoutMs: 30000,
    });
}

async function getIncident(incidentId) {
    return request(`/incidents/${encodeURIComponent(incidentId)}`);
}

async function getTimeline(incidentId) {
    return request(`/incidents/${encodeURIComponent(incidentId)}/timeline`);
}

async function getEvidence(incidentId) {
    return request(`/incidents/${encodeURIComponent(incidentId)}/evidence`);
}

async function getDiagnosis(incidentId) {
    return request(`/incidents/${encodeURIComponent(incidentId)}/diagnosis`);
}

async function getRecommendations(incidentId) {
    return request(`/incidents/${encodeURIComponent(incidentId)}/recommendations`);
}

async function getSimilarIncidents(incidentId) {
    return request(`/incidents/${encodeURIComponent(incidentId)}/similar`);
}

async function runCounterfactual(incidentId, actions = null) {
    return request(`/incidents/${encodeURIComponent(incidentId)}/counterfactual`, {
        method: "POST",
        body: JSON.stringify(actions ? { actions } : {}),
    });
}

async function verifyRecovery(incidentId, payload) {
    return request(`/incidents/${encodeURIComponent(incidentId)}/verify`, {
        method: "POST",
        body: JSON.stringify(payload),
    });
}

async function dryRunRemediation(action) {
    return request("/remediation/dry-run", {
        method: "POST",
        body: JSON.stringify(action),
    });
}

async function createApprovalRequest(payload) {
    return request("/remediation/approvals", {
        method: "POST",
        body: JSON.stringify(payload),
    });
}

async function listApprovals(incidentId = null) {
    const path = incidentId
        ? `/remediation/approvals?incident_id=${encodeURIComponent(incidentId)}`
        : "/remediation/approvals";
    return request(path);
}

async function decideApproval(requestId, payload) {
    return request(`/remediation/approvals/${encodeURIComponent(requestId)}/decide`, {
        method: "POST",
        body: JSON.stringify(payload),
    });
}

async function executeRemediation(action) {
    return request("/remediation/execute", {
        method: "POST",
        body: JSON.stringify(action),
    });
}

async function getRemediationHistory() {
    return request("/remediation/history");
}

async function loadDemoIncidents() {
    return request("/demo/load", {
        method: "POST",
    });
}

window.SentinelAPI = {
    APIRequestError,
    getSystemHealth,
    listIncidents,
    investigateIncident,
    getIncident,
    getTimeline,
    getEvidence,
    getDiagnosis,
    getRecommendations,
    getSimilarIncidents,
    runCounterfactual,
    verifyRecovery,
    dryRunRemediation,
    createApprovalRequest,
    listApprovals,
    decideApproval,
    executeRemediation,
    getRemediationHistory,
    loadDemoIncidents,
};
window.getIncident = getIncident;
window.getTimeline = getTimeline;
window.getEvidence = getEvidence;
window.getDiagnosis = getDiagnosis;
window.getRecommendations = getRecommendations;
window.dryRunRemediation = dryRunRemediation;
window.executeRemediation = executeRemediation;
