import { describe, expect, it } from "vitest";
import { parse, parseAllDocuments } from "yaml";

import {
  buildManifest,
  buildService,
  buildServiceObject,
  buildWorkloadObject,
  controllerOwner,
  cronScheduleError,
  daemonSetEligibility,
  emptyContainer,
  emptyProbe,
  immutableChanges,
  kubernetesMinor,
  newService,
  newWorkload,
  parseService,
  parseWorkload,
  serviceFromWorkload,
  serviceImmutableChanges,
  servicePrefill,
  usedNodePorts,
  serviceNameError,
  validateService,
  validateWorkload,
  type ServiceInput,
  type NodeInfo,
  type WorkloadInput,
  type WorkloadKind,
} from "@/features/workloads/deployment-manifest";
import {
  buildConfigMap, buildSecret, DATA_LIMIT, dockerConfigJson, newConfigMap, newRow, newSecret, parseConfigMap, parseSecret, utf8ToBase64,
  validateConfigMap, validateSecret, type ConfigMapInput,
} from "@/features/workloads/config-manifest";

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

const LIVE_JOB = `
apiVersion: batch/v1
kind: Job
metadata:
  name: migrate
  namespace: apps
  uid: job-uid
  resourceVersion: "9"
  labels: { app: migrate }
spec:
  completions: 1
  parallelism: 1
  backoffLimit: 4
  completionMode: NonIndexed
  suspend: false
  podReplacementPolicy: TerminatingOrFailed
  manualSelector: false
  selector: { matchLabels: { batch.kubernetes.io/controller-uid: job-uid } }
  template:
    metadata:
      labels: { app: migrate, batch.kubernetes.io/controller-uid: job-uid, batch.kubernetes.io/job-name: migrate, controller-uid: job-uid, job-name: migrate }
    spec:
      restartPolicy: Never
      containers: [{ name: migrate, image: migrate:1.0, resources: {} }]
`;

const LIVE_CRON = `
apiVersion: batch/v1
kind: CronJob
metadata: { name: nightly, namespace: apps, uid: cron-uid, resourceVersion: "5" }
spec:
  schedule: "0 3 * * *"
  timeZone: Etc/UTC
  concurrencyPolicy: Forbid
  suspend: false
  successfulJobsHistoryLimit: 3
  failedJobsHistoryLimit: 1
  jobTemplate:
    metadata: { labels: { team: data } }
    spec:
      backoffLimit: 2
      podFailurePolicy: { rules: [{ action: FailJob, onExitCodes: { operator: In, values: [42] } }] }
      template:
        spec:
          restartPolicy: OnFailure
          containers: [{ name: report, image: report:2.0, resources: {} }]
`;

describe("Job and CronJob forms", () => {
  const batch = (kind: "Job" | "CronJob") => ({
    ...newWorkload(kind, "apps"), name: "report", templateLabels: [{ key: "app", value: "report" }],
    containers: [{ ...emptyContainer("report"), image: "report:2.0" }],
  });

  it("builds a Job with run settings and no controller selector, replicas or spread", () => {
    const f = { ...batch("Job"), completions: "5", parallelism: "2", completionMode: "Indexed" as const, backoffLimit: "3", activeDeadlineSeconds: "600", ttlSecondsAfterFinished: "3600", restartPolicy: "OnFailure" as const };
    expect(validateWorkload(f)).toEqual([]);
    const [job] = docs(buildManifest(f));
    expect(job).toMatchObject({ apiVersion: "batch/v1", kind: "Job", metadata: { name: "report", namespace: "apps" } });
    expect(job.spec).toMatchObject({ completions: 5, parallelism: 2, completionMode: "Indexed", backoffLimit: 3, activeDeadlineSeconds: 600, ttlSecondsAfterFinished: 3600 });
    for (const key of ["selector", "replicas", "strategy"]) expect(job.spec[key]).toBeUndefined();
    expect(job.spec.template.metadata.labels).toEqual({ app: "report" });
    expect(job.spec.template.spec.restartPolicy).toBe("OnFailure");
    expect(job.spec.template.spec.topologySpreadConstraints).toBeUndefined();
    // Defaults are left to Kubernetes when the fields are empty.
    const [plain] = docs(buildManifest(batch("Job")));
    expect(Object.keys(plain.spec)).toEqual(["template"]);
    expect(plain.spec.template.spec.restartPolicy).toBe("Never");
  });

  it("builds a CronJob with schedule, time zone, concurrency, history and a Job template", () => {
    const f = { ...batch("CronJob"), schedule: "*/15 2-4 * JAN-MAR MON-FRI", timeZone: "Europe/Berlin", concurrencyPolicy: "Forbid" as const, startingDeadlineSeconds: "120", successfulJobsHistoryLimit: "5", failedJobsHistoryLimit: "2", suspend: true, backoffLimit: "1" };
    expect(validateWorkload(f, false, { kubernetesVersion: "v1.31.4" })).toEqual([]);
    const [cron] = docs(buildManifest(f));
    expect(cron.kind).toBe("CronJob");
    expect(cron.spec).toMatchObject({ schedule: "*/15 2-4 * JAN-MAR MON-FRI", timeZone: "Europe/Berlin", concurrencyPolicy: "Forbid", startingDeadlineSeconds: 120, successfulJobsHistoryLimit: 5, failedJobsHistoryLimit: 2, suspend: true });
    expect(cron.spec.jobTemplate.spec).toMatchObject({ backoffLimit: 1, template: { metadata: { labels: { app: "report" } }, spec: { restartPolicy: "Never" } } });
    const [plain] = docs(buildManifest({ ...batch("CronJob"), schedule: "@daily" }));
    expect(Object.keys(plain.spec)).toEqual(["schedule", "jobTemplate"]);
  });

  it("validates schedules, unsupported time zones and batch policies clearly", () => {
    for (const ok of ["0 3 * * *", "@hourly", "5,35 */2 1-15/2 * 0", "0 0 ? * SUN", "0 12 1 DEC 7"]) expect(cronScheduleError(ok)).toBeNull();
    expect(cronScheduleError("")).toContain("required");
    expect(cronScheduleError("0 3 * *")).toContain("five fields");
    expect(cronScheduleError("60 3 * * *")).toContain("minute");
    expect(cronScheduleError("0 3 32 * *")).toContain("day of month");
    expect(cronScheduleError("0 3 * 13 *")).toContain("month");
    expect(cronScheduleError("0 3 * * MON-SUNDAY")).toContain("day of week");
    expect(cronScheduleError("*/0 * * * *")).toContain("minute");
    expect(cronScheduleError("TZ=UTC 0 3 * * *")).toContain("Time zone field");
    expect(cronScheduleError("@every 1h")).toContain("Unsupported schedule macro");
    expect(kubernetesMinor("v1.24.17+k3s1")).toBe(24);
    expect(kubernetesMinor(null)).toBeNull();
    const f = { ...batch("CronJob"), schedule: "0 3 * * *", timeZone: "Europe/Berlin" };
    expect(validateWorkload(f, false, { kubernetesVersion: "v1.24.17" }).join()).toContain("needs Kubernetes 1.25");
    expect(validateWorkload(f, false, { kubernetesVersion: null })).toEqual([]); // left to the strict server dry run
    expect(validateWorkload({ ...f, timeZone: "Local" }).join()).toContain("IANA name");
    expect(validateWorkload({ ...f, startingDeadlineSeconds: "-5" }).join()).toContain("Starting deadline");
    const job = batch("Job");
    expect(validateWorkload({ ...job, restartPolicy: "Always" }).join()).toContain("Always is not allowed");
    expect(validateWorkload({ ...job, completionMode: "Indexed" }).join()).toContain("needs a completions count");
    expect(validateWorkload({ ...job, completions: "0" }).join()).toContain("Completions");
    expect(validateWorkload({ ...job, backoffLimit: "x" }).join()).toContain("retry limit");
    expect(validateWorkload({ ...job, selector: [] })).toEqual([]); // the Job controller owns the selector
  });

  it("round-trips a live Job and refuses template/completion changes but allows run limits", () => {
    const base = parse(LIVE_JOB);
    const { input, preserved } = parseWorkload(base);
    expect(buildWorkloadObject(input, base)).toEqual(base);
    expect(validateWorkload(input, true)).toEqual([]);
    expect(preserved.join(" | ")).toContain("Job spec fields: suspend, podReplacementPolicy, manualSelector");
    input.parallelism = "3";
    input.ttlSecondsAfterFinished = "600";
    input.activeDeadlineSeconds = "900";
    input.backoffLimit = "8";
    input.labels = [...input.labels, { key: "run", value: "manual" }];
    const allowed = buildWorkloadObject(input, base) as typeof base;
    expect(allowed.spec).toMatchObject({ parallelism: 3, ttlSecondsAfterFinished: 600, activeDeadlineSeconds: 900, backoffLimit: 8 });
    expect(allowed.spec.template).toEqual(base.spec.template);
    expect(allowed.spec.selector).toEqual(base.spec.selector);
    expect(immutableChanges(base, allowed)).toEqual([]);
    const image = parseWorkload(base).input;
    image.containers[0].image = "migrate:1.1";
    image.completions = "2";
    expect(immutableChanges(base, buildWorkloadObject(image, base))).toEqual(["spec.template", "spec.completions"]);
    // Elastic Indexed Jobs may change completions together with parallelism.
    const indexed = { ...base, spec: { ...base.spec, completionMode: "Indexed", completions: 4, parallelism: 4 } };
    const elastic = parseWorkload(indexed).input;
    elastic.completions = "6";
    elastic.parallelism = "6";
    expect(immutableChanges(indexed, buildWorkloadObject(elastic, indexed))).toEqual([]);
  });

  it("round-trips a live CronJob and lets template edits apply to future runs", () => {
    const base = parse(LIVE_CRON);
    const { input, preserved } = parseWorkload(base);
    expect(buildWorkloadObject(input, base)).toEqual(base);
    expect(validateWorkload(input, true, { kubernetesVersion: "v1.30.2" })).toEqual([]);
    expect(input).toMatchObject({ schedule: "0 3 * * *", timeZone: "Etc/UTC", concurrencyPolicy: "Forbid", restartPolicy: "OnFailure", backoffLimit: "2", successfulJobsHistoryLimit: "3" });
    expect(preserved.join(" | ")).toContain("Job template fields: podFailurePolicy");
    input.containers[0].image = "report:2.1";
    input.schedule = "30 4 * * *";
    input.suspend = true;
    const next = buildWorkloadObject(input, base) as typeof base;
    expect(next.spec.jobTemplate.spec.template.spec.containers[0].image).toBe("report:2.1");
    expect(next.spec.jobTemplate.spec.podFailurePolicy).toEqual(base.spec.jobTemplate.spec.podFailurePolicy);
    expect(next.spec.jobTemplate.metadata).toEqual({ labels: { team: "data" } });
    expect(next.spec).toMatchObject({ schedule: "30 4 * * *", suspend: true });
    expect(immutableChanges(base, next)).toEqual([]);
  });
});

const LIVE_SERVICE = {
  apiVersion: "v1", kind: "Service",
  metadata: { name: "web", namespace: "apps", labels: { app: "web" }, annotations: { "example.com/owner": "team-a" } },
  spec: {
    type: "LoadBalancer", clusterIP: "10.0.0.9", clusterIPs: ["10.0.0.9"], ipFamilies: ["IPv4"], ipFamilyPolicy: "SingleStack",
    selector: { app: "web" }, sessionAffinity: "None", externalTrafficPolicy: "Cluster", internalTrafficPolicy: "Cluster",
    allocateLoadBalancerNodePorts: true, loadBalancerClass: "example.com/internal", loadBalancerSourceRanges: ["10.0.0.0/8"],
    ports: [
      { name: "http", port: 80, targetPort: "http", protocol: "TCP", nodePort: 30080, appProtocol: "http" },
      { name: "dns", port: 53, targetPort: 5353, protocol: "UDP", nodePort: 30053 },
    ],
  },
};

describe("Service form", () => {
  const standalone = (patch: Partial<ServiceInput> = {}): ServiceInput => ({ ...newService("apps"), name: "web", selector: [{ key: "app", value: "web" }], ...patch });

  it("shares one builder with Deployment and StatefulSet companion Services", () => {
    const deployment = { ...sample("Deployment"), service: "NodePort" as const };
    const companion = serviceFromWorkload(deployment)!;
    expect(buildService(deployment)).toEqual(buildServiceObject(companion));
    expect(buildServiceObject(companion)).toMatchObject({ metadata: { name: "web", namespace: "apps" }, spec: { type: "NodePort", selector: { app: "web" }, ports: [{ name: "http", port: 80, targetPort: "http" }] } });
    const stateful = { ...sample("StatefulSet"), serviceName: "web", service: "Headless" as const };
    const headless = buildService(stateful)!;
    expect(headless).toEqual(buildServiceObject(serviceFromWorkload(stateful)!));
    expect((headless.spec as Record<string, unknown>).type).toBeUndefined();
    expect(headless.spec).toMatchObject({ clusterIP: "None", selector: { app: "web" } });
  });

  it("builds each supported type with named/numeric targets and protocols", () => {
    const ports = [{ name: "http", port: "80", targetPort: "http", protocol: "TCP" as const, nodePort: "" }, { name: "dns", port: "53", targetPort: "5353", protocol: "UDP" as const, nodePort: "30053" }];
    const cluster = buildServiceObject(standalone({ ports }));
    expect(cluster.spec).toEqual({ type: "ClusterIP", selector: { app: "web" }, ports: [{ name: "http", port: 80, targetPort: "http" }, { name: "dns", port: 53, targetPort: 5353, protocol: "UDP" }] });
    const node = buildServiceObject(standalone({ type: "NodePort", ports, externalTrafficPolicy: "Local" })).spec as { ports: { nodePort?: number }[]; externalTrafficPolicy?: string };
    expect(node.ports.map((p) => p.nodePort)).toEqual([undefined, 30053]);
    expect(node.externalTrafficPolicy).toBe("Local");
    const lb = buildServiceObject(standalone({ type: "LoadBalancer", loadBalancerClass: "example.com/internal", sessionAffinity: "ClientIP" })).spec;
    expect(lb).toMatchObject({ type: "LoadBalancer", loadBalancerClass: "example.com/internal", sessionAffinity: "ClientIP" });
    const headless = buildServiceObject(standalone({ type: "Headless", ports: [], publishNotReadyAddresses: true })).spec;
    expect(headless).toEqual({ clusterIP: "None", selector: { app: "web" }, publishNotReadyAddresses: true });
  });

  it("round-trips a live Service exactly and keeps allocated fields on edit", () => {
    const parsed = parseService(LIVE_SERVICE);
    expect(parsed.unsupported).toBeNull();
    expect(parsed.preserved).toEqual(expect.arrayContaining(["spec.clusterIP 10.0.0.9 (assigned by the cluster)", "spec.ipFamilies (assigned by the cluster)", "spec.loadBalancerSourceRanges", "spec.ports[http].appProtocol"]));
    expect(buildServiceObject(parsed.input, LIVE_SERVICE)).toEqual(LIVE_SERVICE);
    // A blank node port keeps the allocated one; edits change only declared fields.
    const ports = parsed.input.ports.map((p) => (p.name === "http" ? { ...p, nodePort: "", targetPort: "8080" } : p));
    const next = buildServiceObject({ ...parsed.input, ports }, LIVE_SERVICE) as typeof LIVE_SERVICE;
    expect(next.spec.ports[0]).toEqual({ ...LIVE_SERVICE.spec.ports[0], targetPort: 8080 });
    expect(next.spec.clusterIP).toBe("10.0.0.9");
    expect(serviceImmutableChanges(LIVE_SERVICE, next)).toEqual([]);
    // LoadBalancer -> ClusterIP drops node ports and type-specific fields but keeps the cluster IP.
    const cluster = buildServiceObject({ ...parsed.input, type: "ClusterIP" }, LIVE_SERVICE).spec as Record<string, unknown> & { ports: Record<string, unknown>[] };
    expect(cluster.ports.every((p) => p.nodePort === undefined)).toBe(true);
    expect(cluster).toMatchObject({ type: "ClusterIP", clusterIP: "10.0.0.9", ipFamilies: ["IPv4"] });
    for (const key of ["externalTrafficPolicy", "loadBalancerClass", "allocateLoadBalancerNodePorts"]) expect(cluster[key]).toBeUndefined();
    expect(serviceImmutableChanges(LIVE_SERVICE, { spec: cluster })).toEqual([]);
  });

  it("refuses cluster IP and load balancer class changes instead of recreating", () => {
    const parsed = parseService(LIVE_SERVICE).input;
    const headless = buildServiceObject({ ...parsed, type: "Headless" }, LIVE_SERVICE);
    expect(serviceImmutableChanges(LIVE_SERVICE, headless)).toEqual(["spec.clusterIP"]);
    const live = { ...LIVE_SERVICE, spec: { ...LIVE_SERVICE.spec, type: "ClusterIP", clusterIP: "None", clusterIPs: ["None"] } };
    const virtual = buildServiceObject({ ...parseService(live).input, type: "ClusterIP" }, live);
    expect(parseService(live).input.type).toBe("Headless");
    expect(serviceImmutableChanges(live, virtual)).toEqual(["spec.clusterIP"]);
    const reclassed = buildServiceObject({ ...parsed, loadBalancerClass: "example.com/other" }, LIVE_SERVICE);
    expect(serviceImmutableChanges(LIVE_SERVICE, reclassed)).toEqual(["spec.loadBalancerClass"]);
    expect(parseService({ ...LIVE_SERVICE, spec: { type: "ExternalName", externalName: "db.example.com" } }).unsupported).toMatch(/YAML-only/);
  });

  it("allows a leading digit in Service names only from Kubernetes 1.36", () => {
    expect(serviceNameError("1web", { kubernetesVersion: "v1.36.0" })).toBeNull();
    expect(serviceNameError("1web", { kubernetesVersion: "v1.37.2" })).toBeNull();
    expect(serviceNameError("1web", { kubernetesVersion: "v1.35.4" })).toMatch(/needs Kubernetes 1\.36 or later; this cluster reports v1\.35\.4/);
    expect(serviceNameError("1web", { kubernetesVersion: "v1.34.1" })).toMatch(/must start with a letter/);
    expect(serviceNameError("1web")).toMatch(/version is unknown here/);
    expect(serviceNameError("web", { kubernetesVersion: "v1.30.0" })).toBeNull();
    expect(serviceNameError("-web", { kubernetesVersion: "v1.37.0" })).toMatch(/lowercase DNS label/);
    expect(validateService(standalone({ name: "1web" }), false, undefined, { kubernetesVersion: "v1.36.0" })).toEqual([]);
    // Editing keeps the existing name, so the rule is not re-applied.
    expect(validateService({ ...parseService(LIVE_SERVICE).input, name: "1web" }, true, LIVE_SERVICE).join("\n")).not.toMatch(/Service name/);
    // A Deployment's companion Service takes the Deployment name.
    const deployment = { ...sample("Deployment"), name: "1web", service: "ClusterIP" as const };
    expect(validateWorkload(deployment, false, { kubernetesVersion: "v1.35.0" }).join("\n")).toMatch(/Companion service name starts with a digit/);
    expect(validateWorkload(deployment, false, { kubernetesVersion: "v1.36.0" }).join("\n")).not.toMatch(/Companion/);
    expect(validateWorkload({ ...deployment, service: "none" }, false, { kubernetesVersion: "v1.35.0" }).join("\n")).not.toMatch(/Companion/);
  });

  it("validates names, selectors, ports and type-specific fields", () => {
    const errors = (patch: Partial<ServiceInput>) => validateService(standalone(patch)).join("\n");
    expect(validateService(standalone())).toEqual([]);
    expect(errors({ name: "1web" })).toMatch(/version is unknown here, so it must start with a letter/);
    expect(errors({ name: "Web" })).toMatch(/lowercase DNS label/);
    expect(errors({ selector: [] })).toMatch(/Selector labels are required/);
    const two = [{ name: "", port: "80", targetPort: "", protocol: "TCP" as const, nodePort: "" }, { name: "b", port: "81", targetPort: "", protocol: "TCP" as const, nodePort: "" }];
    expect(errors({ ports: two })).toMatch(/needs a name/);
    expect(errors({ ports: [two[1], { ...two[1], port: "81" }] })).toMatch(/unique[\s\S]*pair/);
    expect(errors({ ports: [{ ...two[1], port: "70000" }] })).toMatch(/1–65535/);
    expect(errors({ ports: [{ ...two[1], targetPort: "Bad_Name" }] })).toMatch(/target port/);
    expect(errors({ type: "NodePort", ports: [{ ...two[1], nodePort: "x" }] })).toMatch(/node port must be a number/);
    // Switching a live LoadBalancer to ClusterIP is valid: the builder drops its node ports and traffic policy.
    const live = parseService(LIVE_SERVICE).input;
    expect(validateService({ ...live, type: "ClusterIP" }, true, LIVE_SERVICE)).toEqual([]);
    expect(errors({ type: "LoadBalancer", loadBalancerClass: "bad class" })).toMatch(/qualified name/);
    expect(errors({ ports: [] })).toMatch(/At least one port/);
    expect(validateService(standalone({ type: "Headless", ports: [] }))).toEqual([]);
    // Editing a selectorless Service keeps it selectorless rather than demanding a selector.
    const manual = { ...LIVE_SERVICE, spec: { ...LIVE_SERVICE.spec, selector: undefined } };
    expect(validateService({ ...parseService(manual).input }, true, manual).join()).not.toMatch(/Selector labels/);
  });

  it("reads node ports in use and workload prefill links", () => {
    const used = usedNodePorts([{ name: "a", namespace: "apps", ports: ["80:30080/TCP", "53/UDP"] }, { name: "web", namespace: "apps", ports: ["443:30443/TCP"] }], { name: "web", namespace: "apps" });
    expect([...used.entries()]).toEqual([[30080, "apps/a"]]);
    const prefill = servicePrefill(new URLSearchParams({ name: "web", namespace: "apps", selector: "app=web,tier=front", ports: "http:8080:http/TCP;p53:53:53/UDP" }));
    expect(prefill.selector).toEqual([{ key: "app", value: "web" }, { key: "tier", value: "front" }]);
    expect(prefill.ports).toEqual([{ name: "http", port: "8080", targetPort: "http", protocol: "TCP", nodePort: "" }, { name: "p53", port: "53", targetPort: "53", protocol: "UDP", nodePort: "" }]);
  });
});

describe("ConfigMap and Secret forms", () => {
  const PEM_CERT = "-----BEGIN CERTIFICATE-----\nMIIBszCCAVmgAwIBAgIUZ\n-----END CERTIFICATE-----\n";
  const PEM_KEY = "-----BEGIN PRIVATE KEY-----\nMIGHAgEAMBMGByqGSM49\n-----END PRIVATE KEY-----\n";
  const LIVE_CONFIG = {
    apiVersion: "v1", kind: "ConfigMap",
    metadata: { name: "app", namespace: "apps", labels: { app: "web" }, annotations: { "example.com/owner": "team" } },
    data: { "app.properties": "mode=prod\n", level: "info" },
    binaryData: { "logo.png": "iVBORw0K" },
  };
  const LIVE_SECRET = {
    apiVersion: "v1", kind: "Secret", type: "Opaque",
    metadata: { name: "creds", namespace: "apps", labels: { app: "web" } },
    data: { password: "<redacted>", token: "<redacted>", old: "<redacted>" },
  };
  const decode = (b64: string) => new TextDecoder().decode(Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)));

  it("builds ConfigMaps with text and binary data, and edits them losslessly", () => {
    const created = buildConfigMap({ ...newConfigMap("apps"), name: "app", immutable: true, rows: [
      { ...newRow("level"), value: "debug" },
      { ...newRow("logo.png"), value: "iVBO Rw0K", binary: true },
    ] });
    expect(created).toEqual({ apiVersion: "v1", kind: "ConfigMap", metadata: { name: "app", namespace: "apps" }, immutable: true, data: { level: "debug" }, binaryData: { "logo.png": "iVBORw0K" } });
    const { input } = parseConfigMap(LIVE_CONFIG);
    expect(buildConfigMap(input, LIVE_CONFIG)).toEqual(LIVE_CONFIG);
    const rows = input.rows.map((r) => r.key === "level" ? { ...r, mode: "replace" as const, value: "warn" } : r.key === "logo.png" ? { ...r, mode: "delete" as const } : r);
    const edited = buildConfigMap({ ...input, rows }, LIVE_CONFIG);
    expect(edited.data).toEqual({ "app.properties": "mode=prod\n", level: "warn" });
    expect(edited.binaryData).toBeUndefined();
    expect((edited.metadata as Record<string, unknown>).annotations).toEqual({ "example.com/owner": "team" });
  });

  it("validates ConfigMap keys, sizes, encodings and immutability", () => {
    const errors = (patch: Partial<ConfigMapInput>, editing = false, locked = false) => validateConfigMap({ ...newConfigMap("apps"), name: "app", ...patch }, editing, locked).join("\n");
    expect(errors({ rows: [{ ...newRow("ok.key"), value: "x" }] })).toBe("");
    expect(errors({ rows: [{ ...newRow("bad/key"), value: "x" }] })).toMatch(/Data keys may contain/);
    expect(errors({ rows: [{ ...newRow(".."), value: "x" }] })).toMatch(/not '\.' or '\.\.'/);
    expect(errors({ rows: [{ ...newRow("a"), value: "x" }, { ...newRow("a"), value: "y" }] })).toMatch(/choose Replace/);
    expect(errors({ rows: [{ ...newRow("big"), value: "x".repeat(DATA_LIMIT + 1) }] })).toMatch(/1 MiB/);
    expect(errors({ rows: [{ ...newRow("bin"), value: "not base64!", binary: true }] })).toMatch(/must be base64/);
    expect(errors({ name: "Bad_Name" })).toMatch(/DNS subdomain/);
    const { input, locked } = parseConfigMap({ ...LIVE_CONFIG, immutable: true });
    expect(locked).toBe(true);
    expect(validateConfigMap({ ...input, labels: [{ key: "tier", value: "api" }] }, true, true)).toEqual([]);
    expect(validateConfigMap({ ...input, rows: input.rows.map((r, i) => i ? r : { ...r, mode: "delete" as const }) }, true, true).join("\n")).toMatch(/immutable/);
  });

  it("creates Secrets as base64 data with a preview that hides every value", () => {
    const built = buildSecret({ ...newSecret("apps"), name: "creds", rows: [{ ...newRow("password"), value: "pässwörd-3821" }] });
    expect(built.object).toEqual({ apiVersion: "v1", kind: "Secret", metadata: { name: "creds", namespace: "apps" }, type: "Opaque", data: { password: utf8ToBase64("pässwörd-3821") } });
    expect(decode((built.object.data as Record<string, string>).password)).toBe("pässwörd-3821");
    expect(built.secretKeys).toBeNull();
    const preview = JSON.stringify(built.preview);
    expect(preview).not.toContain("pässwörd");
    expect(preview).not.toContain(utf8ToBase64("pässwörd-3821"));
    expect(preview).toMatch(/hidden: 15 bytes/);
  });

  it("edits Secrets with explicit keep, replace and delete choices and never submits markers", () => {
    const { input, unsupported } = parseSecret(LIVE_SECRET);
    expect(unsupported).toBeNull();
    expect(input.rows.every((r) => r.mode === "keep" && r.value === "")).toBe(true);
    const rows = input.rows.map((r) => r.key === "token" ? { ...r, mode: "replace" as const, value: "new-token" } : r.key === "old" ? { ...r, mode: "delete" as const } : r);
    const built = buildSecret({ ...input, rows, labels: [...input.labels, { key: "tier", value: "api" }] }, LIVE_SECRET);
    expect(built.object.data).toEqual({ token: utf8ToBase64("new-token") });
    expect(built.secretKeys).toEqual({ keep: ["password"], remove: ["old"] });
    expect(JSON.stringify(built.object)).not.toContain("<redacted>");
    expect((built.object.metadata as Record<string, unknown>).labels).toEqual({ app: "web", tier: "api" });
    // Keeping everything submits no values at all.
    expect(buildSecret(input, LIVE_SECRET).object.data).toBeUndefined();
    const placeholder = validateSecret({ ...input, rows: rows.map((r) => r.key === "token" ? { ...r, value: "<redacted>" } : r) }, true, false, LIVE_SECRET).join("\n");
    expect(placeholder).toMatch(/only stands for a withheld value/);
    expect(validateSecret({ ...input, type: "kubernetes.io/tls" }, true, false, LIVE_SECRET).join("\n")).toMatch(/type cannot be changed/);
    expect(parseSecret({ ...LIVE_SECRET, type: "kubernetes.io/basic-auth" }).unsupported).toMatch(/YAML/);
  });

  it("validates TLS Secrets and builds registry credentials", () => {
    const tls = { ...newSecret("apps", "kubernetes.io/tls"), name: "site-tls" };
    expect(tls.rows.map((r) => r.key)).toEqual(["tls.crt", "tls.key"]);
    expect(validateSecret(tls).join("\n")).toMatch(/tls\.crt must be a PEM certificate[\s\S]*tls\.key must be a PEM private key/);
    const filled = { ...tls, rows: [{ ...tls.rows[0], value: PEM_CERT }, { ...tls.rows[1], value: PEM_KEY }] };
    expect(validateSecret(filled)).toEqual([]);
    expect(validateSecret({ ...filled, rows: [filled.rows[0], { ...filled.rows[1], mode: "delete" as const }] }).join("\n")).toMatch(/tls\.key is required/);
    const registry = { ...newSecret("apps", "kubernetes.io/dockerconfigjson"), name: "pull", registry: { server: "registry.example.com", username: "robot", password: "s3cret", email: "" } };
    expect(validateSecret(registry)).toEqual([]);
    expect(validateSecret({ ...registry, registry: { ...registry.registry, password: "" } }).join("\n")).toMatch(/password or token is required/);
    const config = JSON.parse(decode((buildSecret(registry).object.data as Record<string, string>)[".dockerconfigjson"]));
    expect(config).toEqual({ auths: { "registry.example.com": { username: "robot", password: "s3cret", auth: btoa("robot:s3cret") } } });
    expect(dockerConfigJson(registry.registry)).not.toContain("email");
  });
});
