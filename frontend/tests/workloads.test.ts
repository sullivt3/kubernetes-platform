import { describe, expect, it } from "vitest";
import { parse, parseAllDocuments } from "yaml";

import {
  buildManifest,
  buildWorkloadObject,
  controllerOwner,
  daemonSetEligibility,
  emptyContainer,
  emptyProbe,
  immutableChanges,
  newWorkload,
  parseWorkload,
  validateWorkload,
  type NodeInfo,
  type WorkloadInput,
  type WorkloadKind,
} from "@/features/workloads/deployment-manifest";

function sample(kind: WorkloadKind): WorkloadInput {
  const f = newWorkload(kind, "apps");
  const web = {
    ...emptyContainer("web"),
    image: "nginx:1.27",
    imagePullPolicy: "IfNotPresent" as const,
    ports: [{ name: "http", containerPort: "80", protocol: "TCP" as const }],
    env: [
      { type: "value" as const, name: "LOG_LEVEL", value: "debug", source: "", key: "", optional: false },
      { type: "configMapKey" as const, name: "MODE", value: "", source: "web-config", key: "mode", optional: true },
      { type: "secretKey" as const, name: "TOKEN", value: "", source: "web-secret", key: "token", optional: false },
    ],
    envFrom: [{ type: "configMap" as const, source: "shared", prefix: "CFG_", optional: false }],
    startup: { ...emptyProbe("tcp", "http"), failureThreshold: "30" },
    readiness: { ...emptyProbe("http", "http"), path: "/healthz" },
    liveness: { ...emptyProbe("exec"), command: "cat\n/tmp/healthy", initialDelaySeconds: "5" },
    mounts: [{ volume: "cfg", mountPath: "/etc/web", readOnly: true, subPath: "" }, { volume: "data", mountPath: "/data", readOnly: false, subPath: "web" }],
  };
  const sidecar = { ...emptyContainer("sidecar"), image: "busybox:1.36", command: "sh\n-c", args: "tail -f /dev/null", requests: { cpu: "", memory: "" }, limits: { cpu: "", memory: "" }, mounts: [{ volume: "data", mountPath: "/data", readOnly: true, subPath: "" }] };
  return {
    ...f,
    name: "web",
    labels: [{ key: "team", value: "a" }],
    annotations: [{ key: "example.com/owner", value: "team-a" }],
    selector: [{ key: "app", value: "web" }],
    templateLabels: [{ key: "app", value: "web" }, { key: "tier", value: "front" }],
    replicas: 3,
    containers: [web, sidecar],
    volumes: [
      { name: "cfg", type: "configMap", source: "web-config", readOnly: false },
      { name: "data", type: "persistentVolumeClaim", source: "web-data", readOnly: false },
      { name: "scratch", type: "emptyDir", source: "", readOnly: false },
      { name: "tls", type: "secret", source: "web-tls", readOnly: false },
    ],
    pullSecrets: "regcred",
    serviceAccountName: "web",
    nodeSelector: [{ key: "tier", value: "apps" }],
    tolerations: [{ key: "dedicated", operator: "Equal", value: "web", effect: "NoSchedule", seconds: "" }],
    service: kind === "Deployment" ? "NodePort" : "none",
  };
}

const docs = (text: string) => parseAllDocuments(text).map((d) => d.toJS());

describe("shared workload manifests", () => {
  it("builds a two-container Deployment with every common field and a Service", () => {
    const [dep, svc] = docs(buildManifest(sample("Deployment")));
    expect(dep).toMatchObject({ apiVersion: "apps/v1", kind: "Deployment", metadata: { name: "web", namespace: "apps", labels: { team: "a" }, annotations: { "example.com/owner": "team-a" } } });
    expect(dep.spec.replicas).toBe(3);
    expect(dep.spec.selector).toEqual({ matchLabels: { app: "web" } });
    expect(dep.spec.template.metadata.labels).toEqual({ app: "web", tier: "front" });
    expect(dep.spec.strategy).toBeUndefined();
    const spec = dep.spec.template.spec;
    expect(spec.restartPolicy).toBeUndefined();
    const [web, sidecar] = spec.containers;
    expect(web.imagePullPolicy).toBe("IfNotPresent");
    expect(web.ports).toEqual([{ name: "http", containerPort: 80 }]);
    expect(web.env).toEqual([
      { name: "LOG_LEVEL", value: "debug" },
      { name: "MODE", valueFrom: { configMapKeyRef: { name: "web-config", key: "mode", optional: true } } },
      { name: "TOKEN", valueFrom: { secretKeyRef: { name: "web-secret", key: "token" } } },
    ]);
    expect(web.envFrom).toEqual([{ prefix: "CFG_", configMapRef: { name: "shared" } }]);
    expect(web.resources).toEqual({ requests: { cpu: "100m", memory: "128Mi" }, limits: { memory: "256Mi" } });
    expect(web.startupProbe).toEqual({ tcpSocket: { port: "http" }, periodSeconds: 10, failureThreshold: 30 });
    expect(web.readinessProbe).toEqual({ httpGet: { path: "/healthz", port: "http" }, periodSeconds: 10 });
    expect(web.livenessProbe).toEqual({ exec: { command: ["cat", "/tmp/healthy"] }, initialDelaySeconds: 5, periodSeconds: 10 });
    expect(web.volumeMounts).toEqual([{ name: "cfg", mountPath: "/etc/web", readOnly: true }, { name: "data", mountPath: "/data", subPath: "web" }]);
    expect(sidecar).toEqual({ name: "sidecar", image: "busybox:1.36", command: ["sh", "-c"], args: ["tail -f /dev/null"], volumeMounts: [{ name: "data", mountPath: "/data", readOnly: true }] });
    expect(spec.volumes).toEqual([
      { name: "cfg", configMap: { name: "web-config" } },
      { name: "data", persistentVolumeClaim: { claimName: "web-data" } },
      { name: "scratch", emptyDir: {} },
      { name: "tls", secret: { secretName: "web-tls" } },
    ]);
    expect(spec.imagePullSecrets).toEqual([{ name: "regcred" }]);
    expect(spec.serviceAccountName).toBe("web");
    expect(spec.nodeSelector).toEqual({ tier: "apps" });
    expect(spec.tolerations).toEqual([{ key: "dedicated", value: "web", effect: "NoSchedule" }]);
    expect(spec.topologySpreadConstraints).toEqual([{ maxSkew: 1, topologyKey: "kubernetes.io/hostname", whenUnsatisfiable: "ScheduleAnyway", labelSelector: { matchLabels: { app: "web" } } }]);
    expect(svc).toMatchObject({ kind: "Service", spec: { type: "NodePort", selector: { app: "web" }, ports: [{ name: "http", port: 80, targetPort: "http" }] } });
  });

  it("builds a Deployment strategy only when requested and omits the Service on demand", () => {
    const recreate = docs(buildManifest({ ...sample("Deployment"), strategy: "Recreate", service: "none" }));
    expect(recreate).toHaveLength(1);
    expect(recreate[0].spec.strategy).toEqual({ type: "Recreate" });
    const rolling = docs(buildManifest({ ...sample("Deployment"), maxSurge: "1", maxUnavailable: "25%" }))[0];
    expect(rolling.spec.strategy).toEqual({ type: "RollingUpdate", rollingUpdate: { maxSurge: 1, maxUnavailable: "25%" } });
  });

  it("builds a standalone Pod with a kind-correct restart policy and no controller fields", () => {
    const [pod] = docs(buildManifest({ ...sample("Pod"), restartPolicy: "Never", spreadAcrossNodes: false }));
    expect(pod).toMatchObject({ apiVersion: "v1", kind: "Pod", metadata: { name: "web", namespace: "apps", labels: { app: "web", tier: "front" } } });
    expect(pod.spec.restartPolicy).toBe("Never");
    expect(pod.spec.containers).toHaveLength(2);
    expect(pod.spec.replicas).toBeUndefined();
    expect(pod.spec.selector).toBeUndefined();
    expect(pod.metadata.annotations).toBeUndefined();
  });

  it("builds a standalone ReplicaSet without a Service or strategy", () => {
    const out = docs(buildManifest(sample("ReplicaSet")));
    expect(out).toHaveLength(1);
    expect(out[0]).toMatchObject({ apiVersion: "apps/v1", kind: "ReplicaSet", spec: { replicas: 3, selector: { matchLabels: { app: "web" } } } });
    expect(out[0].spec.strategy).toBeUndefined();
    expect(out[0].spec.template.spec.containers.map((c: { name: string }) => c.name)).toEqual(["web", "sidecar"]);
  });

  it("validates kind policies, selectors and references", () => {
    for (const kind of ["Pod", "Deployment", "ReplicaSet"] as const) expect(validateWorkload(sample(kind))).toEqual([]);
    const bad = sample("Deployment");
    const errors = validateWorkload({
      ...bad,
      name: "Bad_Name",
      replicas: -1,
      selector: [{ key: "app", value: "other" }],
      maxSurge: "0", maxUnavailable: "0%",
      containers: [
        { ...bad.containers[0], image: "", ports: [{ name: "http_bad", containerPort: "70000", protocol: "TCP" }], readiness: { ...emptyProbe("http", "metrics"), path: "health" }, mounts: [{ volume: "missing", mountPath: "data", readOnly: false, subPath: "../x" }] },
        { ...bad.containers[1], name: "web", env: [{ type: "secretKey", name: "X", value: "", source: "", key: "", optional: false }] },
      ],
      tolerations: [{ key: "k", operator: "Exists", value: "v", effect: "NoSchedule", seconds: "30" }],
    }).join(" | ");
    for (const pattern of [/Name:/, /Replicas/, /selector label/, /both be zero/, /image is required/, /ports must be/, /port names/, /not declared/, /must start with \//, /declared volume/, /absolute/, /sub-paths/, /unique/, /references need/, /Exists cannot/, /NoExecute/]) expect(errors).toMatch(pattern);
    expect(validateWorkload({ ...sample("Pod"), restartPolicy: "Sometimes" as never }).join()).toMatch(/Restart policy/);
    expect(validateWorkload({ ...sample("ReplicaSet"), selector: [] }).join()).toMatch(/at least one label/);
    expect(validateWorkload({ ...sample("Deployment"), containers: [] }).join()).toMatch(/At least one container/);
    const noPorts = sample("Deployment");
    expect(validateWorkload({ ...noPorts, containers: noPorts.containers.map((c) => ({ ...c, ports: [], startup: emptyProbe(), readiness: emptyProbe() })) }).join()).toMatch(/Service needs/);
  });
});

// A live-shaped object with server defaults and fields the form does not represent.
const LIVE = `
apiVersion: apps/v1
kind: Deployment
metadata:
  name: api
  namespace: prod
  labels: {app: api}
  annotations:
    example.com/config: |
      {"a": 1}
  finalizers: [example.com/protect]
spec:
  replicas: 2
  revisionHistoryLimit: 5
  progressDeadlineSeconds: 600
  selector:
    matchLabels: {app: api}
    matchExpressions: [{key: track, operator: In, values: [stable]}]
  strategy:
    type: RollingUpdate
    rollingUpdate: {maxSurge: 25%, maxUnavailable: 1}
  template:
    metadata:
      labels: {app: api, track: stable}
    spec:
      initContainers:
      - name: migrate
        image: api:1.0
        command: [migrate]
      securityContext: {runAsNonRoot: true}
      affinity:
        nodeAffinity:
          requiredDuringSchedulingIgnoredDuringExecution:
            nodeSelectorTerms: [{matchExpressions: [{key: zone, operator: In, values: [a]}]}]
      dnsPolicy: ClusterFirst
      restartPolicy: Always
      serviceAccount: api
      serviceAccountName: api
      topologySpreadConstraints:
      - {maxSkew: 2, topologyKey: zone, whenUnsatisfiable: DoNotSchedule, labelSelector: {matchLabels: {app: api}}}
      - {maxSkew: 1, topologyKey: kubernetes.io/hostname, whenUnsatisfiable: ScheduleAnyway, labelSelector: {matchLabels: {app: api}}}
      tolerations:
      - {key: node.kubernetes.io/not-ready, operator: Exists, effect: NoExecute, tolerationSeconds: 300}
      volumes:
      - name: tmp
        emptyDir: {medium: Memory, sizeLimit: 64Mi}
      - name: host
        hostPath: {path: /var/log}
      - name: cfg
        configMap: {name: api, items: [{key: a, path: a.conf}], defaultMode: 420}
      containers:
      - name: api
        image: api:1.0
        imagePullPolicy: IfNotPresent
        args: ["--flag=a\\nb"]
        ports: [{name: http, containerPort: 8080, protocol: TCP, hostPort: 8080}]
        env:
        - {name: POD_IP, valueFrom: {fieldRef: {fieldPath: status.podIP}}}
        - {name: MODE, valueFrom: {configMapKeyRef: {name: api, key: mode}}}
        - {name: EMPTY}
        resources:
          requests: {cpu: 100m, memory: 64Mi, ephemeral-storage: 1Gi}
          limits: {memory: 128Mi}
        readinessProbe:
          httpGet: {path: /ready, port: http, scheme: HTTP, httpHeaders: [{name: X, value: y}]}
          periodSeconds: 10
        livenessProbe:
          grpc: {port: 9000}
        securityContext: {readOnlyRootFilesystem: true}
        terminationMessagePath: /dev/termination-log
        volumeMounts:
        - {name: tmp, mountPath: /tmp}
        - {name: host, mountPath: /host, readOnly: true, mountPropagation: HostToContainer}
      - name: proxy
        image: envoy:1.30
        resources: {}
`;

describe("lossless edits", () => {
  const base = parse(LIVE);

  it("round-trips an unchanged live object exactly, listing preserved advanced fields", () => {
    const { input, preserved } = parseWorkload(base);
    expect(buildWorkloadObject(input, base)).toEqual(base);
    expect(validateWorkload(input, true)).toEqual([]);
    const summary = preserved.join(" | ");
    for (const text of ["initContainers", "securityContext", "affinity", "dnsPolicy", "topology spread", "advanced volume", "matchExpressions", "container api: securityContext", "advanced env", "advanced probe", "multi-line command/args", "other resource settings", "multi-line metadata"]) expect(summary).toContain(text);
  });

  it("changes only declared fields and keeps unknown/advanced content", () => {
    const { input } = parseWorkload(base);
    input.replicas = 4;
    input.containers[0].image = "api:1.1";
    input.containers[0].env[1] = { ...input.containers[0].env[1], key: "mode2", optional: true };
    input.containers[0].requests.cpu = "200m";
    input.containers[0].readiness.path = "/readyz";
    input.containers[1].ports = [{ name: "admin", containerPort: "9901", protocol: "TCP" }];
    input.strategy = "Recreate";
    const next = buildWorkloadObject(input, base) as typeof base;
    const pod = next.spec.template.spec;
    const api = pod.containers[0];
    expect(next.spec.replicas).toBe(4);
    expect(next.spec.strategy).toEqual({ type: "Recreate" });
    expect(next.spec.revisionHistoryLimit).toBe(5);
    expect(next.metadata.finalizers).toEqual(["example.com/protect"]);
    expect(next.metadata.annotations["example.com/config"]).toBe('{"a": 1}\n');
    expect(next.spec.selector.matchExpressions).toHaveLength(1);
    expect(pod.initContainers).toEqual(base.spec.template.spec.initContainers);
    expect(pod.affinity).toEqual(base.spec.template.spec.affinity);
    expect(pod.topologySpreadConstraints).toEqual(base.spec.template.spec.topologySpreadConstraints);
    expect(pod.volumes).toEqual(base.spec.template.spec.volumes);
    expect(api.image).toBe("api:1.1");
    expect(api.args).toEqual(["--flag=a\nb"]);
    expect(api.env[0]).toEqual({ name: "POD_IP", valueFrom: { fieldRef: { fieldPath: "status.podIP" } } });
    expect(api.env[1]).toEqual({ name: "MODE", valueFrom: { configMapKeyRef: { name: "api", key: "mode2", optional: true } } });
    expect(api.env[2]).toEqual({ name: "EMPTY" });
    expect(api.resources.requests).toEqual({ cpu: "200m", memory: "64Mi", "ephemeral-storage": "1Gi" });
    expect(api.readinessProbe.httpGet).toEqual({ path: "/readyz", port: "http", scheme: "HTTP", httpHeaders: [{ name: "X", value: "y" }] });
    expect(api.livenessProbe).toEqual({ grpc: { port: 9000 } });
    expect(api.ports[0].hostPort).toBe(8080);
    expect(api.volumeMounts[1].mountPropagation).toBe("HostToContainer");
    expect(api.securityContext).toEqual({ readOnlyRootFilesystem: true });
    expect(pod.containers[1]).toEqual({ name: "proxy", image: "envoy:1.30", resources: {}, ports: [{ name: "admin", containerPort: 9901 }] });
    expect(immutableChanges(base, next)).toEqual([]);
  });

  it("reorders, removes and adds containers without losing a moved container's fields", () => {
    const { input } = parseWorkload(base);
    input.containers = [input.containers[1], input.containers[0], { ...emptyContainer("extra"), image: "busybox", requests: { cpu: "", memory: "" }, limits: { cpu: "", memory: "" } }];
    const pod = (buildWorkloadObject(input, base) as typeof base).spec.template.spec;
    expect(pod.containers.map((c: { name: string }) => c.name)).toEqual(["proxy", "api", "extra"]);
    expect(pod.containers[1].securityContext).toEqual({ readOnlyRootFilesystem: true });
    input.containers = [input.containers[1]];
    expect((buildWorkloadObject(input, base) as typeof base).spec.template.spec.containers).toHaveLength(1);
  });

  it("detects immutable selector changes on controllers instead of replacing them", () => {
    const { input } = parseWorkload(base);
    input.selector = [{ key: "app", value: "api2" }];
    input.templateLabels = [{ key: "app", value: "api2" }, { key: "track", value: "stable" }];
    expect(immutableChanges(base, buildWorkloadObject(input, base))).toEqual(["spec.selector"]);
    const renamed = { ...parseWorkload(base).input, name: "api-2" };
    expect(immutableChanges(base, buildWorkloadObject(renamed, base))).toContain("metadata.name");
  });

  it("allows only API-mutable Pod changes", () => {
    const pod = { apiVersion: "v1", kind: "Pod", metadata: { name: "p", namespace: "d", labels: { a: "b" }, ownerReferences: [{ apiVersion: "apps/v1", kind: "ReplicaSet", name: "rs", uid: "u1", controller: true }] }, spec: { nodeName: "n1", restartPolicy: "Always", containers: [{ name: "c", image: "x:1", resources: {} }], tolerations: [{ key: "a", operator: "Exists" }] } };
    const { input } = parseWorkload(pod);
    expect(buildWorkloadObject(input, pod)).toEqual(pod);
    input.containers[0].image = "x:2";
    input.templateLabels = [{ key: "a", value: "c" }];
    input.tolerations = [...input.tolerations, { key: "b", operator: "Exists", value: "", effect: "", seconds: "" }];
    const allowed = buildWorkloadObject(input, pod);
    expect(immutableChanges(pod, allowed)).toEqual([]);
    expect((allowed.metadata as { ownerReferences: unknown[] }).ownerReferences).toHaveLength(1);
    input.containers[0].env = [{ type: "value", name: "A", value: "1", source: "", key: "", optional: false }];
    input.restartPolicy = "Never";
    input.tolerations = [];
    const blocked = immutableChanges(pod, buildWorkloadObject(input, pod));
    expect(blocked).toEqual(expect.arrayContaining(["spec.restartPolicy", "spec.containers[c].env", expect.stringContaining("spec.tolerations")]));
    input.containers = [...input.containers, { ...emptyContainer("d"), image: "y" }];
    expect(immutableChanges(pod, buildWorkloadObject(input, pod)).join()).toContain("added, removed");
    expect(controllerOwner(pod)).toEqual({ kind: "ReplicaSet", name: "rs", uid: "u1" });
    expect(controllerOwner({ metadata: { ownerReferences: [{ kind: "X", name: "y" }] } })).toBeNull();
  });
});

const LIVE_STS = `
apiVersion: apps/v1
kind: StatefulSet
metadata:
  name: db
  namespace: data
  uid: sts-uid
  resourceVersion: "41"
  labels: { app: db }
spec:
  replicas: 3
  serviceName: db
  podManagementPolicy: OrderedReady
  revisionHistoryLimit: 10
  persistentVolumeClaimRetentionPolicy: { whenDeleted: Retain, whenScaled: Retain }
  updateStrategy: { type: RollingUpdate, rollingUpdate: { partition: 0 } }
  selector: { matchLabels: { app: db } }
  template:
    metadata: { labels: { app: db } }
    spec:
      terminationGracePeriodSeconds: 30
      securityContext: { fsGroup: 999 }
      containers:
        - name: db
          image: postgres:17.2
          ports: [{ name: pg, containerPort: 5432 }]
          resources: { requests: { cpu: 250m, memory: 256Mi } }
          volumeMounts: [{ name: data, mountPath: /var/lib/postgresql/data, subPath: pgdata }]
  volumeClaimTemplates:
    - apiVersion: v1
      kind: PersistentVolumeClaim
      metadata: { name: data }
      spec:
        accessModes: [ReadWriteOnce]
        storageClassName: local-path
        volumeMode: Filesystem
        resources: { requests: { storage: 1Gi } }
      status: { phase: Pending }
`;

const LIVE_DS = `
apiVersion: apps/v1
kind: DaemonSet
metadata: { name: agent, namespace: ops, uid: ds-uid, resourceVersion: "7" }
spec:
  revisionHistoryLimit: 10
  selector: { matchLabels: { app: agent } }
  updateStrategy: { type: RollingUpdate, rollingUpdate: { maxUnavailable: 1, maxSurge: 0 } }
  template:
    metadata: { labels: { app: agent } }
    spec:
      hostNetwork: true
      priorityClassName: system-node-critical
      nodeSelector: { kubernetes.io/os: linux }
      affinity: { nodeAffinity: { requiredDuringSchedulingIgnoredDuringExecution: { nodeSelectorTerms: [{ matchExpressions: [{ key: node-role.kubernetes.io/edge, operator: DoesNotExist }] }] } } }
      tolerations: [{ key: node-role.kubernetes.io/control-plane, operator: Exists, effect: NoSchedule }]
      containers: [{ name: agent, image: agent:1.0, resources: {} }]
`;

describe("StatefulSet and DaemonSet forms", () => {
  it("builds a StatefulSet with its headless Service first, claim templates, partition and retention", () => {
    const f = { ...sample("StatefulSet"), serviceName: "web", service: "Headless" as const, partition: "1", minReadySeconds: "10", retainOnScale: "Delete" as const,
      claimTemplates: [{ name: "state", storageClass: "local-path", accessMode: "ReadWriteOnce" as const, size: "2Gi" }] };
    f.containers[0].mounts = [...f.containers[0].mounts, { volume: "state", mountPath: "/state", readOnly: false, subPath: "" }];
    expect(validateWorkload(f)).toEqual([]);
    const [svc, sts] = docs(buildManifest(f));
    expect(svc).toMatchObject({ kind: "Service", metadata: { name: "web", namespace: "apps" }, spec: { clusterIP: "None", selector: { app: "web" }, ports: [{ name: "http", port: 80, targetPort: "http" }] } });
    expect(sts.kind).toBe("StatefulSet");
    expect(sts.spec).toMatchObject({ replicas: 3, serviceName: "web", minReadySeconds: 10, updateStrategy: { rollingUpdate: { partition: 1 } }, persistentVolumeClaimRetentionPolicy: { whenScaled: "Delete" } });
    expect(sts.spec.podManagementPolicy).toBeUndefined();
    expect(sts.spec.updateStrategy.type).toBeUndefined();
    expect(sts.spec.volumeClaimTemplates).toEqual([{ metadata: { name: "state" }, spec: { accessModes: ["ReadWriteOnce"], storageClassName: "local-path", resources: { requests: { storage: "2Gi" } } } }]);
    expect(sts.spec.template.spec.containers[0].volumeMounts.at(-1)).toEqual({ name: "state", mountPath: "/state" });
    // OnDelete drops rolling settings; Parallel is written explicitly; no Service without a name.
    const onDelete = buildWorkloadObject({ ...f, strategy: "OnDelete", podManagementPolicy: "Parallel" }) as { spec: Record<string, unknown> };
    expect(onDelete.spec.updateStrategy).toEqual({ type: "OnDelete" });
    expect(onDelete.spec.podManagementPolicy).toBe("Parallel");
    expect(docs(buildManifest({ ...f, service: "none" }))).toHaveLength(1);
  });

  it("validates StatefulSet identity, storage and strategy rules", () => {
    const f = { ...sample("StatefulSet"), serviceName: "web", service: "Headless" as const };
    const errors = (patch: Partial<WorkloadInput>) => validateWorkload({ ...f, ...patch }).join(" | ");
    expect(errors({ name: "a".repeat(53), selector: [], templateLabels: [] })).toContain("limited to 52");
    expect(errors({ serviceName: "" })).toContain("Name the governing Service");
    expect(errors({ serviceName: "Bad_Name" })).toContain("Governing Service name");
    expect(errors({ strategy: "Recreate" })).toContain("RollingUpdate or OnDelete");
    expect(errors({ partition: "-1" })).toContain("Partition");
    expect(errors({ minReadySeconds: "x" })).toContain("Minimum ready seconds");
    expect(errors({ claimTemplates: [{ name: "d", storageClass: "", accessMode: "ReadWriteOnce", size: "0Gi" }] })).toContain("storage size");
    expect(errors({ claimTemplates: [{ name: "d", storageClass: "Bad Class", accessMode: "ReadWriteOnce", size: "1Gi" }] })).toContain("Storage class");
    expect(errors({ claimTemplates: [{ name: "data", storageClass: "", accessMode: "ReadWriteOnce", size: "1Gi" }] })).toContain("cannot share a name");
    expect(errors({ claimTemplates: [{ name: "d", storageClass: "", accessMode: "ReadWriteOnce", size: "1Gi" }, { name: "d", storageClass: "", accessMode: "ReadWriteOnce", size: "1Gi" }] })).toContain("unique");
    // A mount may name a claim template on a StatefulSet but not on a Deployment.
    const mount = { volume: "pg", mountPath: "/pg", readOnly: false, subPath: "" };
    const withClaim = { ...f, claimTemplates: [{ name: "pg", storageClass: "", accessMode: "ReadWriteOnce" as const, size: "1Gi" }] };
    withClaim.containers = [{ ...f.containers[0], mounts: [mount] }, f.containers[1]];
    expect(validateWorkload(withClaim)).toEqual([]);
    expect(validateWorkload({ ...withClaim, kind: "Deployment", service: "none" }).join()).toContain("declared volume");
  });

  it("round-trips a live StatefulSet and refuses immutable storage/identity edits", () => {
    const base = parse(LIVE_STS);
    const { input, preserved } = parseWorkload(base);
    expect(buildWorkloadObject(input, base)).toEqual(base);
    expect(validateWorkload(input, true)).toEqual([]);
    expect(preserved.join(" | ")).toContain("StatefulSet spec fields: revisionHistoryLimit");
    expect(input.claimTemplates[0]).toMatchObject({ name: "data", size: "1Gi", storageClass: "local-path", advanced: false });
    input.containers[0].image = "postgres:17.3";
    input.replicas = 4;
    input.partition = "2";
    input.retainOnDelete = "Delete";
    const next = buildWorkloadObject(input, base) as typeof base;
    expect(next.spec.template.spec.containers[0].image).toBe("postgres:17.3");
    expect(next.spec.updateStrategy).toEqual({ type: "RollingUpdate", rollingUpdate: { partition: 2 } });
    expect(next.spec.volumeClaimTemplates).toEqual(base.spec.volumeClaimTemplates);
    expect(next.spec.template.spec.securityContext).toEqual({ fsGroup: 999 });
    expect(immutableChanges(base, next)).toEqual([]);
    const blocked = parseWorkload(base).input;
    blocked.claimTemplates = [{ ...blocked.claimTemplates[0], size: "5Gi" }];
    blocked.serviceName = "db-2";
    blocked.podManagementPolicy = "Parallel";
    expect(immutableChanges(base, buildWorkloadObject(blocked, base))).toEqual(expect.arrayContaining(["spec.volumeClaimTemplates", "spec.serviceName", "spec.podManagementPolicy"]));
  });

  it("builds a DaemonSet without replicas and edits it keeping scheduling fields", () => {
    const f = { ...sample("DaemonSet"), maxUnavailable: "10%", maxSurge: "0" };
    expect(validateWorkload(f)).toEqual([]);
    const [ds] = docs(buildManifest(f));
    expect(ds.kind).toBe("DaemonSet");
    expect(ds.spec.replicas).toBeUndefined();
    expect(ds.spec.updateStrategy).toEqual({ rollingUpdate: { maxUnavailable: "10%", maxSurge: 0 } });
    expect(ds.spec.template.spec.topologySpreadConstraints).toBeUndefined();
    expect(validateWorkload({ ...f, maxUnavailable: "0" }).join()).toContain("cannot both be zero");
    const base = parse(LIVE_DS);
    const { input } = parseWorkload(base);
    expect(buildWorkloadObject(input, base)).toEqual(base);
    expect(input).toMatchObject({ strategy: "RollingUpdate", maxUnavailable: "1", maxSurge: "0" });
    input.containers[0].image = "agent:1.1";
    input.strategy = "OnDelete";
    const next = buildWorkloadObject(input, base) as typeof base;
    const pod = next.spec.template.spec;
    expect(pod.containers[0].image).toBe("agent:1.1");
    expect(next.spec.updateStrategy).toEqual({ type: "OnDelete" });
    for (const key of ["hostNetwork", "priorityClassName", "nodeSelector", "affinity", "tolerations"]) expect(pod[key]).toEqual(base.spec.template.spec[key]);
    expect(next.spec.replicas).toBeUndefined();
    expect(immutableChanges(base, next)).toEqual([]);
    input.selector = [{ key: "app", value: "agent2" }];
    input.templateLabels = [{ key: "app", value: "agent2" }];
    expect(immutableChanges(base, buildWorkloadObject(input, base))).toEqual(["spec.selector"]);
  });

  it("previews DaemonSet node eligibility from labels and taints", () => {
    const nodes: NodeInfo[] = [
      { name: "cp", labels: { "kubernetes.io/os": "linux" }, taints: [{ key: "node-role.kubernetes.io/control-plane", value: null, effect: "NoSchedule" }] },
      { name: "w1", labels: { "kubernetes.io/os": "linux" }, taints: [{ key: "node.kubernetes.io/unschedulable", value: null, effect: "NoSchedule" }] },
      { name: "w2", labels: { "kubernetes.io/os": "linux", gpu: "yes" }, taints: [{ key: "gpu", value: "yes", effect: "PreferNoSchedule" }] },
      { name: "win", labels: { "kubernetes.io/os": "windows" }, taints: [] },
    ];
    const linux = [{ key: "kubernetes.io/os", value: "linux" }];
    expect(daemonSetEligibility(nodes, linux, [])).toEqual({ eligible: ["w1", "w2"], labelMismatch: ["win"], tainted: ["cp"] });
    const cp = [{ key: "node-role.kubernetes.io/control-plane", operator: "Exists" as const, value: "", effect: "NoSchedule" as const, seconds: "" }];
    expect(daemonSetEligibility(nodes, linux, cp).eligible).toEqual(["cp", "w1", "w2"]);
    expect(daemonSetEligibility(nodes, [{ key: "gpu", value: "yes" }], []).eligible).toEqual(["w2"]);
  });
});
