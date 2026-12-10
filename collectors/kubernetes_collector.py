from datetime import datetime, timezone
from typing import Any

from kubernetes import client, config
from kubernetes.client.exceptions import ApiException

from collectors.base import BaseCollector
from models.evidence import Evidence


class KubernetesCollector(BaseCollector):
    def __init__(
        self,
        *,
        kubeconfig_path: str | None = None,
        in_cluster: bool = False,
        namespace: str | None = None,
        allow_unavailable: bool = False,
        request_timeout: int = 10,
    ):
        self.namespace = namespace
        self.request_timeout = request_timeout
        self.available = False
        self.connection_mode = "unconfigured"
        self.last_error: str | None = None
        self.core_api: Any = None
        self.apps_api: Any = None

        try:
            if in_cluster:
                config.load_incluster_config()
                self.connection_mode = "in_cluster"
            elif kubeconfig_path:
                config.load_kube_config(config_file=kubeconfig_path)
                self.connection_mode = "kubeconfig"
            else:
                try:
                    config.load_kube_config()
                    self.connection_mode = "kubeconfig"
                except config.ConfigException:
                    config.load_incluster_config()
                    self.connection_mode = "in_cluster"

            self.core_api = client.CoreV1Api()
            self.apps_api = client.AppsV1Api()
            self.available = True
        except Exception as exc:
            self.last_error = str(exc)
            if not allow_unavailable:
                raise

    def health_check(self) -> dict[str, Any]:
        if not self.available or self.core_api is None:
            return {
                "available": False,
                "mode": self.connection_mode,
                "error": self.last_error or "Kubernetes client not configured",
            }
        try:
            self.core_api.list_namespace(_request_timeout=min(5, self.request_timeout))
            return {
                "available": True,
                "mode": self.connection_mode,
                "error": None,
            }
        except ApiException as exc:
            if exc.status == 403 and self.namespace:
                try:
                    self.core_api.list_namespaced_pod(
                        namespace=self.namespace,
                        limit=1,
                        _request_timeout=min(5, self.request_timeout),
                    )
                    return {
                        "available": True,
                        "mode": self.connection_mode,
                        "scoped_namespace": self.namespace,
                        "error": None,
                    }
                except Exception as inner_exc:
                    return {
                        "available": False,
                        "mode": self.connection_mode,
                        "error": str(inner_exc),
                    }
            return {
                "available": False,
                "mode": self.connection_mode,
                "error": f"Kubernetes API error ({exc.status}): {exc.reason}",
            }
        except Exception as exc:
            return {
                "available": False,
                "mode": self.connection_mode,
                "error": str(exc),
            }

    def collect(self, namespace: str | None = None) -> list[Evidence]:
        if not self.available or self.core_api is None:
            return []
        target_ns = namespace or self.namespace
        evidence: list[Evidence] = []

        evidence.extend(self.collect_pods(namespace=target_ns))
        evidence.extend(self.collect_events(namespace=target_ns))
        evidence.extend(self.collect_deployments(namespace=target_ns))
        evidence.extend(self.collect_services(namespace=target_ns))
        if target_ns is None:
            try:
                evidence.extend(self.collect_nodes())
            except ApiException:
                # Least-privilege namespaced roles may not have node list permissions.
                pass

        return evidence

    def collect_pods(self, namespace: str | None = None) -> list[Evidence]:
        if not self.available or self.core_api is None:
            return []
        target_ns = namespace or self.namespace
        if target_ns:
            pods = self.core_api.list_namespaced_pod(namespace=target_ns)
        else:
            pods = self.core_api.list_pod_for_all_namespaces()

        evidence = []

        for pod in pods.items:
            containers = []

            for container_status in pod.status.container_statuses or []:
                state = container_status.state
                last_state = container_status.last_state

                containers.append(
                    {
                        "name": container_status.name,
                        "ready": container_status.ready,
                        "restart_count": container_status.restart_count,
                        "state": {
                            "waiting": (
                                {
                                    "reason": state.waiting.reason,
                                    "message": state.waiting.message,
                                }
                                if state.waiting
                                else None
                            ),
                            "running": (
                                {
                                    "started_at": state.running.started_at,
                                }
                                if state.running
                                else None
                            ),
                            "terminated": (
                                {
                                    "reason": state.terminated.reason,
                                    "message": state.terminated.message,
                                    "exit_code": state.terminated.exit_code,
                                    "started_at": state.terminated.started_at,
                                    "finished_at": state.terminated.finished_at,
                                }
                                if state.terminated
                                else None
                            ),
                        },
                        "last_state": {
                            "terminated": (
                                {
                                    "reason": last_state.terminated.reason,
                                    "message": last_state.terminated.message,
                                    "exit_code": last_state.terminated.exit_code,
                                    "started_at": last_state.terminated.started_at,
                                    "finished_at": last_state.terminated.finished_at,
                                }
                                if last_state.terminated
                                else None
                            ),
                        },
                    }
                )

            conditions = {}

            for condition in pod.status.conditions or []:
                conditions[condition.type] = {
                    "status": condition.status,
                    "reason": condition.reason,
                    "message": condition.message,
                    "last_transition_time": condition.last_transition_time,
                }

            evidence.append(
                Evidence(
                    source="kubernetes",
                    evidence_type="pod",
                    timestamp=datetime.now(timezone.utc),
                    namespace=pod.metadata.namespace,
                    resource=pod.metadata.name,
                    data={
                        "phase": pod.status.phase,
                        "pod_ip": pod.status.pod_ip,
                        "node_name": pod.spec.node_name,
                        "host_ip": pod.status.host_ip,
                        "start_time": pod.status.start_time,
                        "containers": containers,
                        "conditions": conditions,
                    },
                )
            )

        return evidence

    def collect_events(self, namespace: str | None = None) -> list[Evidence]:
        if not self.available or self.core_api is None:
            return []
        target_ns = namespace or self.namespace
        if target_ns:
            events = self.core_api.list_namespaced_event(namespace=target_ns)
        else:
            events = self.core_api.list_event_for_all_namespaces()

        evidence = []

        for event in events.items:
            event_time = (
                event.last_timestamp
                or event.event_time
                or event.first_timestamp
                or datetime.now(timezone.utc)
            )

            if event_time.tzinfo is None:
                event_time = event_time.replace(tzinfo=timezone.utc)

            resource_name = None

            if event.involved_object:
                resource_name = event.involved_object.name

            evidence.append(
                Evidence(
                    source="kubernetes",
                    evidence_type="event",
                    timestamp=event_time,
                    namespace=event.metadata.namespace,
                    resource=resource_name,
                    data={
                        "reason": event.reason,
                        "message": event.message,
                        "type": event.type,
                        "count": event.count,
                        "kind": (
                            event.involved_object.kind
                            if event.involved_object
                            else None
                        ),
                    },
                )
            )

        return evidence

    def collect_deployments(self, namespace: str | None = None) -> list[Evidence]:
        if not self.available or self.apps_api is None:
            return []
        target_ns = namespace or self.namespace
        if target_ns:
            deployments = self.apps_api.list_namespaced_deployment(namespace=target_ns)
        else:
            deployments = self.apps_api.list_deployment_for_all_namespaces()

        evidence = []

        for deployment in deployments.items:
            status = deployment.status
            spec = deployment.spec

            evidence.append(
                Evidence(
                    source="kubernetes",
                    evidence_type="deployment",
                    timestamp=datetime.now(timezone.utc),
                    namespace=deployment.metadata.namespace,
                    resource=deployment.metadata.name,
                    data={
                        "desired_replicas": spec.replicas,
                        "available_replicas": status.available_replicas or 0,
                        "ready_replicas": status.ready_replicas or 0,
                        "updated_replicas": status.updated_replicas or 0,
                    },
                )
            )

        return evidence

    def collect_services(self, namespace: str | None = None) -> list[Evidence]:
        if not self.available or self.core_api is None:
            return []
        target_ns = namespace or self.namespace
        if target_ns:
            services = self.core_api.list_namespaced_service(namespace=target_ns)
        else:
            services = self.core_api.list_service_for_all_namespaces()

        evidence = []

        for service in services.items:
            ports = []

            for port in service.spec.ports or []:
                ports.append(
                    {
                        "name": port.name,
                        "port": port.port,
                        "target_port": str(port.target_port),
                        "protocol": port.protocol,
                    }
                )

            evidence.append(
                Evidence(
                    source="kubernetes",
                    evidence_type="service",
                    timestamp=datetime.now(timezone.utc),
                    namespace=service.metadata.namespace,
                    resource=service.metadata.name,
                    data={
                        "type": service.spec.type,
                        "cluster_ip": service.spec.cluster_ip,
                        "selector": service.spec.selector or {},
                        "ports": ports,
                    },
                )
            )

        return evidence

    def collect_nodes(self) -> list[Evidence]:
        nodes = self.core_api.list_node()

        evidence = []

        for node in nodes.items:
            conditions = {}

            for condition in node.status.conditions or []:
                conditions[condition.type] = condition.status

            evidence.append(
                Evidence(
                    source="kubernetes",
                    evidence_type="node",
                    timestamp=datetime.now(timezone.utc),
                    namespace=None,
                    resource=node.metadata.name,
                    data={
                        "ready": conditions.get("Ready"),
                        "memory_pressure": conditions.get("MemoryPressure"),
                        "disk_pressure": conditions.get("DiskPressure"),
                        "pid_pressure": conditions.get("PIDPressure"),
                        "unschedulable": node.spec.unschedulable or False,
                        "capacity_cpu": node.status.capacity.get("cpu"),
                        "capacity_memory": node.status.capacity.get("memory"),
                        "allocatable_cpu": node.status.allocatable.get("cpu"),
                        "allocatable_memory": node.status.allocatable.get(
                            "memory"
                        ),
                    },
                )
            )

        return evidence