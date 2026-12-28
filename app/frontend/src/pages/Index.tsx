import { Menu, X } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AcceptanceFailurePanel } from '@/components/studio/AcceptanceFailurePanel';
import { ArtifactEditor } from '@/components/studio/ArtifactEditor';
import { ArtifactPreview } from '@/components/studio/ArtifactPreview';
import { BuildTerminal } from '@/components/studio/BuildTerminal';
import { CheckpointResume } from '@/components/studio/CheckpointResume';
import { ContractEditorDialog } from '@/components/studio/ContractEditorDialog';
import { ConversationStream } from '@/components/studio/ConversationStream';
import { ProjectRail } from '@/components/studio/ProjectRail';
import { RequirementComposer } from '@/components/studio/RequirementComposer';
import { ToolConfirmationCard } from '@/components/studio/ToolConfirmationCard';
import { VersionHistoryDialog } from '@/components/studio/VersionHistoryDialog';
import { useBuildTerminal } from '@/hooks/useBuildTerminal';
import { StudioOperation } from '@/lib/studio-operation';
import { describeContractPatchError, describeError, readAcceptanceFailure, readPendingConfirmation, studioApi, contractSectionLabel, type AcceptanceFailure, type BuildResponse, type ChangePayload, type ContractPatch, type ContractRevisionChange, type DraftCommit, type GenerationMode, type ManualEditSecurity, type ModelOption, type OutlinePayload, type PendingConfirmation, type PlanPayload, type ProjectDetail, type ProjectSummary, type QuestionAnswerResponse, type StudioMessage, type VersionDetail, type VersionSummary } from '@/lib/studio';
import { cn } from '@/lib/utils';

const SUGGESTIONS = ['一个记录每日饮水量的追踪器，带进度环', '团队任务看板，支持新增、拖动状态、筛选', '个人记账本，按分类统计月度支出', '读书笔记库，支持标签和搜索'];
const planToText = (plan: PlanPayload) => [plan.summary, '', ...plan.steps.map((step, i) => `${i + 1}. ${step.title} — ${step.detail}`)].join('\n');

/** 连续确认轮数上限：整页重做与功能移除最多各确认一次，避免死循环。 */
const MAX_CONFIRM_ROUNDS = 2;

/** 把 409 的待确认信息转成用户可读文案；用户取消时返回 false。 */
const confirmPendingChange = (pending: PendingConfirmation): boolean => {
  if (typeof window === 'undefined' || typeof window.confirm !== 'function') return false;
  if (pending.type === 'full_rebuild') {
    return window.confirm(
      `小改无法安全应用（${pending.reason ?? '页面结构不兼容'}）。是否允许整页重做？整页重做可能改动本次未提及的区块。`
    );
  }
  const labels = (pending.removed ?? []).filter(Boolean).join('、') || '未说明的功能';
  return window.confirm(`本次变更会移除未在需求中明确说明的功能：${labels}。确认继续保存本次修改？`);
};

/** Phase 19：验收未执行或无可执行断言时，必须由用户显式确认，且不记为“验收通过”。 */
const confirmAcceptance = (status: 'unverified' | 'not_applicable'): boolean => {
  if (typeof window === 'undefined' || typeof window.confirm !== 'function') return false;
  const reason =
    status === 'not_applicable'
      ? '本次改动没有可执行的行为可以验收。'
      : '行为验收未能执行（预览或验收环境不可用）。';
  return window.confirm(`${reason}当前内容将标记为「未验收」，是否继续？`);
};

export default function StudioPage() {
  const navigate = useNavigate();
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [activeProject, setActiveProject] = useState<ProjectSummary | null>(null);
  const [messages, setMessages] = useState<StudioMessage[]>([]);
  // 版本列表只含已显式“存为版本”的 tag；草稿提交走独立的 drafts 列表。
  const [versions, setVersions] = useState<VersionSummary[]>([]);
  const [drafts, setDrafts] = useState<DraftCommit[]>([]);
  // 当前指针指向的版本行；没有 tag 表示当前内容仍是草稿，可“存为版本”。
  const [currentVersion, setCurrentVersion] = useState<VersionSummary | null>(null);
  const [artifactHtml, setArtifactHtml] = useState<string | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [activeVersion, setActiveVersion] = useState<number | null>(null);
  const [requirement, setRequirement] = useState('');
  const [revision, setRevision] = useState('');
  const [changeIntent, setChangeIntent] = useState<'auto' | 'feature' | 'revision'>('auto');
  const [models, setModels] = useState<ModelOption[]>([]);
  const [profile, setProfile] = useState('');
  const [multiAgent, setMultiAgent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [stageLabel, setStageLabel] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [building, setBuilding] = useState(false);
  const [runningPlan, setRunningPlan] = useState<number | null>(null);
  const [editing, setEditing] = useState(false);
  // N2：进入手动编辑前的基准版本；丢弃与契约 patch 都必须以它为父。
  const [editBaseline, setEditBaseline] = useState<{ id: number; label: string } | null>(null);
  const [pendingContractPatch, setPendingContractPatch] = useState<ContractPatch | null>(null);
  const [contractOpen, setContractOpen] = useState(false);
  const [contractError, setContractError] = useState<string | null>(null);
  const [acceptanceFailure, setAcceptanceFailure] = useState<AcceptanceFailure | null>(null);
  const [failureVersionId, setFailureVersionId] = useState<number | null>(null);
  const [confirmingFailure, setConfirmingFailure] = useState(false);
  const [failureConfirmError, setFailureConfirmError] = useState<string | null>(null);
  const [securityNotice, setSecurityNotice] = useState<ManualEditSecurity | null>(null);
  const [contractNotice, setContractNotice] = useState<{ changes: ContractRevisionChange[] } | null>(null);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const [mobileTab, setMobileTab] = useState<'chat' | 'preview'>('chat');
  const [drawer, setDrawer] = useState(false);
  // 写工具确认列表的刷新信号：项目详情刷新或决策后递增，重新拉取待确认记录。
  const [confirmTick, setConfirmTick] = useState(0);
  const operation = useMemo(() => new StudioOperation(setBusy, setError, describeError), []);
  const terminal = useBuildTerminal();
  // 恢复入口以最近一条带 iteration_id 的消息为准；无迭代或接口 404 时组件自行隐藏。
  const latestIterationId = useMemo(() => {
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      const value = messages[index].meta?.iteration_id;
      if (typeof value === 'number') return value;
    }
    return null;
  }, [messages]);

  const updateSummary = (project: ProjectSummary) => {
    setActiveProject(project);
    setProjects(previous => [project, ...previous.filter(item => item.id !== project.id)]);
  };
  /** 草稿与版本分两次取：版本只含 tag，草稿只含提交，两者不共用编号。 */
  const loadVersionLists = async (projectId: number) => {
    const [versionList, draftList] = await Promise.all([
      studioApi.listVersions(projectId),
      studioApi.listDrafts(projectId),
    ]);
    setVersions(versionList.versions);
    setDrafts(draftList.drafts);
  };
  const applyDetail = async (detail: ProjectDetail) => {
    updateSummary(detail.project);
    setMessages(detail.messages);
    setArtifactHtml(detail.current_artifact ?? null);
    setPreviewUrl(null);
    setActiveVersion(detail.project.current_version ?? null);
    setCurrentVersion(detail.versions.find(item => item.internal_version_no === detail.project.current_version) ?? null);
    setEditing(false);
    setEditBaseline(null);
    setPendingContractPatch(null);
    setContractOpen(false);
    setContractError(null);
    setAcceptanceFailure(null);
    setFailureVersionId(null);
    setFailureConfirmError(null);
    setSecurityNotice(null);
    setContractNotice(null);
    setVersionsOpen(false);
    setChangeIntent('auto');
    setConfirmTick(tick => tick + 1);
    await loadVersionLists(detail.project.id);
  };

  /** 进入手动编辑：记录进入前的基准，丢弃与契约 patch 都以它为准。 */
  const startEditing = (version?: VersionSummary | VersionDetail | null) => {
    const baseline = version ?? currentVersion;
    setEditBaseline(baseline ? { id: baseline.id, label: baseline.tag ?? '草稿' } : null);
    setPendingContractPatch(null);
    setContractError(null);
    setAcceptanceFailure(null);
    setFailureVersionId(null);
    setFailureConfirmError(null);
    setContractNotice(null);
    setEditing(true);
  };

  useEffect(() => {
    void operation.run(async () => {
      setStageLabel('正在读取共享项目与模型配置…');
      try {
        setProjects(await studioApi.listProjects());
        const response = await studioApi.models();
        setModels(response.profiles);
        setProfile(response.profiles[0]?.key ?? response.default_profile);
        setMultiAgent(response.multi_agent_enabled === true);
      } finally { setStageLabel(''); }
    });
  }, [operation]);

  const startNewProject = () => {
    if (operation.busy) return;
    setActiveProject(null); setMessages([]); setVersions([]); setDrafts([]); setCurrentVersion(null); setArtifactHtml(null); setPreviewUrl(null);
    setActiveVersion(null); setError(null); setMobileTab('chat'); setDrawer(false); setChangeIntent('auto');
    terminal.reset();
  };
  const openProject = (project: ProjectSummary) => operation.run(async () => {
    setStageLabel('正在读取项目…');
    try {
      await applyDetail(await studioApi.getProject(project.id));
      setDrawer(false);
      void terminal.loadLatest(project.id);
    }
    finally { setStageLabel(''); }
  });
  const removeProject = (project: ProjectSummary) => operation.run(async () => {
    setStageLabel('正在删除项目及历史记录…');
    try {
      await studioApi.deleteProject(project.id);
      setProjects(previous => previous.filter(item => item.id !== project.id));
      if (activeProject?.id === project.id) {
        setActiveProject(null); setMessages([]); setVersions([]); setDrafts([]); setCurrentVersion(null); setArtifactHtml(null); setPreviewUrl(null); setActiveVersion(null);
        terminal.reset();
      }
    } finally { setStageLabel(''); }
  });

  const submitRequirement = () => {
    const text = requirement.trim();
    if (!text || operation.busy || models.length === 0) return;
    const selectedProfile = profile;
    let project = activeProject;
    let savedMessage: StudioMessage | null = null;
    let creationAttempted = false;
    let creationBaseline: number[] | null = null;
    let messageAttempted = false;
    let messageBaseline: number[] | null = null;
    const clean = text.replace(/\s+/g, ' ');
    const projectName = clean.length > 24 ? `${clean.slice(0, 24)}…` : clean;
    void operation.run(async () => {
      setStageLabel('正在保存需求并取得模拟计划…');
      try {
        if (!project) {
          if (!creationBaseline) creationBaseline = (await studioApi.listProjects()).map(item => item.id);
          if (creationAttempted) {
            project = (await studioApi.listProjects()).find(item => !creationBaseline!.includes(item.id) && item.name === projectName && item.description === text) ?? null;
          }
          if (!project) {
            creationAttempted = true;
            project = await studioApi.createProject(projectName, text);
          }
          updateSummary(project);
        }
        if (!savedMessage) {
          if (!messageBaseline) messageBaseline = (await studioApi.getProject(project.id)).messages.map(item => item.id);
          if (messageAttempted) {
            savedMessage = (await studioApi.getProject(project.id)).messages.find(item => !messageBaseline!.includes(item.id) && item.role === 'user' && item.kind === 'requirement' && item.content === text) ?? null;
          }
          if (!savedMessage) {
            messageAttempted = true;
            savedMessage = await studioApi.appendMessage(project.id, { role: 'user', kind: 'requirement', content: text });
          }
          setMessages(previous => [...previous.filter(item => item.id !== savedMessage!.id), savedMessage!]);
          setRequirement('');
        }
        // 多 Agent 开关打开时先走问题卡澄清；无追问或开关关闭时保持原单 Agent 流程。
        if (multiAgent) {
          const asked = await studioApi.askQuestions(project.id, text, selectedProfile);
          if (asked.questions.length > 0 && asked.message) {
            const questionMessage = asked.message;
            setMessages(previous => [
              ...previous.filter(item => item.id !== questionMessage.id),
              questionMessage,
            ]);
            setRequirement('');
            return;
          }
        }
        const buildId = await terminal.begin(project.id);
        terminal.watch(project.id, buildId);
        await studioApi.plan(project.id, text, selectedProfile, buildId, {
          base_version_id: currentVersion?.id,
          change_kind: changeIntent === 'auto' ? undefined : changeIntent,
        });
        await applyDetail(await studioApi.getProject(project.id));
      } finally { setStageLabel(''); }
    });
  };

  const executeChange = async (params: {
    projectId: number;
    requirement: string;
    planSummary: string;
    profileKey: string;
    baseVersionId?: number;
    revisionNote?: string;
    generationMode?: GenerationMode;
    iterationId?: number;
    outline?: OutlinePayload;
    html?: string;
    note?: string;
    removeAssertionIds?: string[];
    confirmAssertionRemoval?: boolean;
    contractPatch?: ContractPatch;
  }) => {
    const buildId = await terminal.begin(params.projectId);
    terminal.watch(params.projectId, buildId);
    let outline = params.outline;
    let outlineMode: 'full' | 'outline_patch' | 'fallback' | undefined;
    if (!params.html && !outline) {
      setStageLabel('正在取得模拟页面结构…');
      let allowFullRebuild = false;
      for (let round = 0; ; round += 1) {
        try {
          const outlineResult = await studioApi.outline(
            params.projectId,
            params.requirement,
            params.planSummary,
            params.profileKey,
            buildId,
            params.iterationId,
            params.baseVersionId,
            params.generationMode,
            allowFullRebuild
          );
          outline = outlineResult.outline;
          outlineMode = outlineResult.generation_mode ?? outlineResult.outline_mode;
          break;
        } catch (failure) {
          const pending = readPendingConfirmation(failure);
          // 只有「整页重做」能在 Outline 阶段被确认；其他 409 原样抛出。
          if (!pending || pending.type !== 'full_rebuild' || round >= MAX_CONFIRM_ROUNDS || !confirmPendingChange(pending)) {
            throw failure;
          }
          allowFullRebuild = true;
          setStageLabel('正在按确认结果整页重做页面结构…');
        }
      }
    }
    setStageLabel(params.html ? '正在保存编辑并重跑预览…' : '正在保存修改并重跑预览…');
    const payload: ChangePayload = {
      requirement: params.requirement,
      plan_summary: params.planSummary,
      outline,
      profile: params.profileKey,
      base_version_id: params.baseVersionId,
      revision_note: params.revisionNote,
      change_kind: params.generationMode,
      outline_mode: outlineMode,
      iteration_id: params.iterationId,
      html: params.html,
      note: params.note,
      remove_assertion_ids: params.removeAssertionIds,
      confirm_assertion_removal: params.confirmAssertionRemoval,
      contract_patch: params.contractPatch,
    };
    for (let round = 0; ; round += 1) {
      try {
        return await studioApi.change(params.projectId, payload, buildId);
      } catch (failure) {
        const acceptance = readAcceptanceFailure(failure);
        // 失败断言不可确认；只有“未执行/无可执行断言”允许用户确认后带风险发布。
        if (
          acceptance &&
          (acceptance.status === 'unverified' || acceptance.status === 'not_applicable') &&
          round < MAX_CONFIRM_ROUNDS &&
          confirmAcceptance(acceptance.status)
        ) {
          payload.confirm_acceptance = true;
          setStageLabel('正在按确认结果保存未验收内容…');
          continue;
        }
        const pending = readPendingConfirmation(failure);
        if (!pending || round >= MAX_CONFIRM_ROUNDS || !confirmPendingChange(pending)) throw failure;
        if (pending.type === 'full_rebuild') {
          // 用户确认整页重做：显式带 fallback，服务端才不会静默重写。
          payload.generation_mode = 'fallback';
          setStageLabel('正在按确认结果整页重做页面…');
        } else {
          payload.confirm_feature_removal = true;
          setStageLabel('正在按确认结果保存修改…');
        }
      }
    }
  };

  /** 未验证失败现场的一次确认：只推进指针并写审计，不标记为验收通过。 */
  const confirmFailureUnverified = () => {
    if (!activeProject || !failureVersionId || operation.busy) return;
    const projectId = activeProject.id;
    const versionId = failureVersionId;
    setConfirmingFailure(true);
    setFailureConfirmError(null);
    void operation.run(async () => {
      setStageLabel('正在确认未验证版本…');
      try {
        await studioApi.confirmUnverified(projectId, versionId, {
          confirm: true,
          reason: '手动编辑失败现场确认继承断言未通过',
        });
        setAcceptanceFailure(null);
        setFailureVersionId(null);
        setEditing(false);
        setEditBaseline(null);
        setPendingContractPatch(null);
        await applyDetail(await studioApi.getProject(projectId));
      } catch (failure) {
        setFailureConfirmError(describeError(failure));
      } finally {
        setConfirmingFailure(false);
        setStageLabel('');
      }
    });
  };

  const approvePlan = (message: StudioMessage) => {
    const plan = message.meta.plan;
    const req = message.meta.requirement?.trim();
    if (operation.busy || !plan || !req || !activeProject || message.meta.approved) return;
    const projectId = activeProject.id;
    const selectedProfile = profile;
    const baseVersion = currentVersion;
    const generationMode: GenerationMode | undefined = changeIntent === 'auto' ? undefined : changeIntent;
    const revisionNote = changeIntent === 'revision' ? req : undefined;
    let built: BuildResponse | null = null;
    void operation.run(async () => {
      setBuilding(true); setRunningPlan(message.id);
      try {
        if (!built) {
          built = await executeChange({
            projectId,
            requirement: req,
            planSummary: planToText(plan),
            profileKey: selectedProfile,
            baseVersionId: baseVersion?.id,
            revisionNote,
            generationMode,
            iterationId: message.meta.iteration_id,
          });
        }
        updateSummary(built.project);
        setArtifactHtml(built.artifact_html); setActiveVersion(built.version.internal_version_no ?? null);
        await applyDetail(await studioApi.getProject(projectId));
        // applyDetail 会按“刚打开项目”的语义清空预览地址，构建成功后必须再写回。
        setPreviewUrl(built.preview_url ?? null);
        setMobileTab('preview');
      } finally { setBuilding(false); setRunningPlan(null); setStageLabel(''); }
    });
  };

  const answerQuestions = (message: StudioMessage, answers: Record<string, string>) => {
    if (operation.busy || !activeProject) return;
    const projectId = activeProject.id;
    const selectedProfile = profile;
    const baseVersion = currentVersion;
    let answered: QuestionAnswerResponse | null = null;
    void operation.run(async () => {
      setStageLabel('正在整理补充信息并重新生成计划…');
      try {
        if (!answered) {
          answered = await studioApi.answerQuestion(
            projectId,
            message.id,
            Object.entries(answers).map(([id, answer]) => ({ id, answer }))
          );
        }
        const buildId = await terminal.begin(projectId);
        terminal.watch(projectId, buildId);
        await studioApi.plan(projectId, answered.requirement, selectedProfile, buildId, {
          base_version_id: baseVersion?.id,
          change_kind: changeIntent === 'auto' ? undefined : changeIntent,
        });
        await applyDetail(await studioApi.getProject(projectId));
      } finally { setStageLabel(''); }
    });
  };

  const restoreVersion = (version: VersionSummary) => {
    if (!activeProject || operation.busy || version.id === currentVersion?.id) return;
    const projectId = activeProject.id;
    let restored = false;
    void operation.run(async () => {
      setStageLabel('正在恢复历史版本…');
      try {
        if (!restored) {
          const summary = await studioApi.restore(projectId, version.id);
          restored = true;
          updateSummary(summary); setActiveVersion(summary.current_version ?? null);
          // 已恢复但网页尚未读到，清除旧预览，避免把旧网页标为当前版。
          setArtifactHtml(null); setPreviewUrl(null);
        }
        const detail = await studioApi.getVersion(version.id, projectId);
        setArtifactHtml(detail.artifact_html ?? null); setPreviewUrl(null);
        await applyDetail(await studioApi.getProject(projectId));
      } catch (failure) {
        // 用户可见文案只写 tag（草稿写“草稿”），不暴露内部行号。
        if (restored) throw new Error(`已恢复到 ${version.tag ?? '草稿'}，但读取页面失败；重试仅重新读取。${describeError(failure)}`);
        throw failure;
      } finally { setStageLabel(''); }
    });
  };

  /** 把当前草稿显式存为版本；无 tag 的当前行才可存。 */
  const saveCurrentVersion = () => {
    if (!activeProject || !currentVersion || currentVersion.tag || operation.busy) return;
    const projectId = activeProject.id;
    const versionId = currentVersion.id;
    void operation.run(async () => {
      setStageLabel('正在把当前草稿存为版本…');
      try {
        await studioApi.saveVersion(versionId, projectId);
        const detail = await studioApi.getProject(projectId);
        updateSummary(detail.project);
        setActiveVersion(detail.project.current_version ?? null);
        setCurrentVersion(detail.versions.find(item => item.internal_version_no === detail.project.current_version) ?? null);
        await loadVersionLists(projectId);
      } finally { setStageLabel(''); }
    });
  };

  const revisePlan = (message: StudioMessage) => {
    if (!operation.busy) { setRequirement(message.meta.requirement ?? ''); setMobileTab('chat'); }
  };

  const submitRevision = () => {
    const note = revision.trim();
    if (!note || operation.busy || !activeProject || !currentVersion || models.length === 0) return;
    const projectId = activeProject.id;
    const selectedProfile = profile;
    const baseVersion = currentVersion;
    let built: BuildResponse | null = null;
    void operation.run(async () => {
      setBuilding(true);
      try {
        if (!built) {
          built = await executeChange({
            projectId,
            requirement: note,
            planSummary: '',
            profileKey: selectedProfile,
            baseVersionId: baseVersion.id,
            revisionNote: note,
            generationMode: 'revision',
          });
        }
        updateSummary(built.project);
        setArtifactHtml(built.artifact_html); setActiveVersion(built.version.internal_version_no ?? null);
        await applyDetail(await studioApi.getProject(projectId));
        // 同上：详情刷新不得覆盖本次构建刚取得的沙箱预览地址。
        setPreviewUrl(built.preview_url ?? null);
        setRevision('');
        setMobileTab('preview');
      } finally { setBuilding(false); setStageLabel(''); }
    });
  };

  const submitEdit = (html: string, note: string) => {
    if (operation.busy || !activeProject) return;
    const projectId = activeProject.id;
    const baseVersion = currentVersion;
    const baseVersionId = editBaseline?.id ?? baseVersion?.id;
    const contractPatch = pendingContractPatch ?? undefined;
    let built: BuildResponse | null = null;
    setSecurityNotice(null);
    setContractNotice(null);
    setAcceptanceFailure(null);
    setFailureVersionId(null);
    void operation.run(async () => {
      setBuilding(true);
      try {
        if (!built) {
          try {
            built = await executeChange({
              projectId,
              requirement: note.trim() || '手动编辑源码',
              planSummary: baseVersion?.label ?? '',
              profileKey: profile,
              baseVersionId,
              generationMode: 'manual_edit',
              html,
              note,
              contractPatch,
            });
          } catch (failure) {
            // 契约错误按字段展示，并重新打开契约编辑定位；不得只报“保存失败”。
            const contractIssue = describeContractPatchError(failure);
            if (contractIssue) {
              setContractError(contractIssue.message);
              setContractOpen(true);
            }
            const acceptance = readAcceptanceFailure(failure);
            if (acceptance) {
              setAcceptanceFailure(acceptance);
              setFailureConfirmError(null);
              setEditing(true);
              // 失败版本已落为草稿，刷新列表让“失败现场”可定位；不推进指针。
              const latest = await studioApi.getProject(projectId);
              updateSummary(latest.project);
              setMessages(latest.messages);
              const newest = latest.versions.reduce<VersionSummary | null>(
                (current, item) =>
                  !current || item.internal_version_no > current.internal_version_no ? item : current,
                null
              );
              setFailureVersionId(newest?.id ?? null);
              await loadVersionLists(projectId);
            }
            throw failure;
          }
        }
        updateSummary(built.project);
        setArtifactHtml(built.artifact_html);
        setActiveVersion(built.version.internal_version_no ?? null);
        setEditing(false);
        await applyDetail(await studioApi.getProject(projectId));
        setPreviewUrl(built.preview_url ?? null);
        setMobileTab('preview');
        // 安全扫描默认 warn：提交后用可见的非阻断提示说明结果。
        const detail = await studioApi.getVersion(built.version.id, projectId).catch(() => null);
        const security = detail?.manual_edit_security ?? null;
        setSecurityNotice(
          security && security.mode === 'warn' && (security.warnings?.length ?? 0) > 0 ? security : null
        );
        // 契约编辑提交后立刻给出可读的变更记录；历史明细可在版本详情回看。
        if (contractPatch?.operations.length) {
          const revisionList = await studioApi
            .getContractRevisions(built.version.id, projectId)
            .catch(() => null);
          const changes = revisionList?.revisions.flatMap((item) => item.changes) ?? [];
          setContractNotice(changes.length ? { changes } : null);
        }
      } finally { setBuilding(false); setStageLabel(''); }
    });
  };

  /** 丢弃本次手动编辑：回到进入编辑前的基准，未确认的草稿由服务端标记 discarded。 */
  const discardEdit = () => {
    if (!activeProject || !editBaseline || operation.busy) return;
    const projectId = activeProject.id;
    const baseVersionId = editBaseline.id;
    void operation.run(async () => {
      setStageLabel('正在丢弃本次编辑…');
      try {
        await studioApi.discardEdit(projectId, { base_version_id: baseVersionId });
        setEditing(false);
        setEditBaseline(null);
        setPendingContractPatch(null);
        setContractError(null);
        setAcceptanceFailure(null);
        setFailureVersionId(null);
        setFailureConfirmError(null);
        setSecurityNotice(null);
        setContractNotice(null);
        await applyDetail(await studioApi.getProject(projectId));
      } finally { setStageLabel(''); }
    });
  };

  const hasPendingPlan = messages.some(item => item.kind === 'plan' && !item.meta.approved);
  const rail = <ProjectRail projects={projects} activeId={activeProject?.id ?? null} loading={busy && projects.length === 0} busy={busy} activeNav="studio" onSelect={openProject} onCreate={startNewProject} onDelete={removeProject} onNavigate={target => { if (!operation.busy && target !== 'studio') navigate(`/${target}`); }} />;

  return <div className="flex h-screen overflow-hidden bg-paper">
    <div className="hidden w-[248px] shrink-0 md:block">{rail}</div>
    {drawer && <div className="fixed inset-0 z-40 flex bg-black/30 md:hidden"><div className="w-[280px] bg-paper"><button aria-label="关闭项目列表" disabled={busy} onClick={() => setDrawer(false)} className="m-2 p-2"><X /></button>{rail}</div></div>}
    <main className="flex min-w-0 flex-1 flex-col">
      <header className="flex h-14 shrink-0 items-center gap-3 border-b border-line px-4">
        <button aria-label="打开项目列表" disabled={busy} onClick={() => setDrawer(true)} className="p-2 md:hidden"><Menu size={18} /></button>
        <div className="min-w-0"><h1 className="truncate text-sm font-semibold text-ink">{activeProject?.name || '新的原型'}</h1><p className="mono text-[10.5px] text-ink-soft">{activeProject ? `${activeProject.current_version_tag ?? '草稿'} · ${versions.length} 个版本 · ${drafts.length} 份草稿` : '共享工作台'}</p></div>
        <div className="ml-auto flex gap-1 lg:hidden">{(['chat', 'preview'] as const).map(tab => <button key={tab} disabled={busy} onClick={() => setMobileTab(tab)} className={cn('rounded px-2 py-1 text-xs', mobileTab === tab ? 'bg-brand-soft text-brand-ink' : 'text-ink-soft')}>{tab === 'chat' ? '对话' : '预览'}</button>)}</div>
      </header>
      {securityNotice ? (
        <div role="status" className="flex shrink-0 flex-wrap items-center gap-2 border-b border-amber-200 bg-amber-50 px-4 py-1.5 text-[11.5px] text-amber-800">
          <span className="font-medium">安全扫描提示（不阻断）</span>
          <span>
            发现 {securityNotice.warnings?.length ?? 0} 项常规提示；
            本次提交已保存为草稿，可在版本详情的“安全扫描”查看明细。
          </span>
          <button
            type="button"
            aria-label="关闭安全扫描提示"
            onClick={() => setSecurityNotice(null)}
            className="ml-auto flex h-5 w-5 items-center justify-center rounded text-amber-700 hover:bg-amber-100"
          >
            <X className="h-3.5 w-3.5" strokeWidth={1.9} />
          </button>
        </div>
      ) : null}
      {contractNotice ? (
        <div role="status" className="flex shrink-0 flex-wrap items-center gap-2 border-b border-line bg-paper px-4 py-1.5 text-[11.5px] text-ink-soft">
          <span className="font-medium text-ink">契约变更已记录</span>
          <span>{contractNotice.changes.length} 处</span>
          <span className="min-w-0 flex-1 truncate">
            {contractNotice.changes
              .map((change) => {
                const op = change.op === 'add' ? '新增' : change.op === 'remove' ? '删除' : '修改';
                return `${op} ${contractSectionLabel(change.section)} · ${change.key ?? '未记录'}`;
              })
              .join('；')}
          </span>
          <button
            type="button"
            aria-label="关闭契约变更提示"
            onClick={() => setContractNotice(null)}
            className="ml-auto flex h-5 w-5 items-center justify-center rounded text-ink-faint hover:bg-paper"
          >
            <X className="h-3.5 w-3.5" strokeWidth={1.9} />
          </button>
        </div>
      ) : null}
      {acceptanceFailure ? (
        <AcceptanceFailurePanel
          failure={acceptanceFailure}
          onDismiss={() => setAcceptanceFailure(null)}
          onEdit={() => setEditing(true)}
          onOpenContract={() => setContractOpen(true)}
          onConfirm={
            failureVersionId != null && acceptanceFailure.status === 'unverified'
              ? confirmFailureUnverified
              : undefined
          }
          confirming={confirmingFailure}
          confirmError={failureConfirmError}
        />
      ) : null}
      <div className="flex min-h-0 min-w-0 flex-1 overflow-hidden">
        <section aria-label="需求对话" className={cn('flex min-h-0 min-w-0 w-full flex-col lg:w-[46%] lg:shrink-0 lg:border-r lg:border-line', mobileTab === 'preview' && 'hidden lg:flex')}>
          {messages.length === 0 && !busy && !error ? (
            <div className="flex flex-1 flex-col justify-center px-6">
              <h2 className="text-[22px] font-semibold text-ink">
                描述需求，先看计划，<br />确认后查看固定预览。
              </h2>
              <p className="mt-3 text-sm leading-7 text-ink-soft">
                {models.length === 0
                  ? '请先在设置中添加自己的 API Key。添加前输入框不可用，只能查看已有项目。'
                  : '生成会调用你配置的 API。生成和编辑先落在草稿，点“存为版本”后才进入版本列表。'}
              </p>
              {models.length === 0 && (
                <button
                  type="button"
                  onClick={() => navigate('/settings')}
                  className="mt-4 inline-flex h-9 w-fit items-center rounded-md bg-brand px-3 text-[12.5px] font-medium text-white transition-opacity hover:opacity-90"
                >
                  去设置添加 API Key
                </button>
              )}
            </div>
          ) : (
            <ConversationStream messages={messages} planState={building ? 'running' : hasPendingPlan ? 'pending' : 'done'} runningPlanId={runningPlan} onApprove={approvePlan} onRevise={revisePlan} onRetry={operation.canRetry ? () => void operation.retry() : undefined} busy={busy} error={error} buildStage={stageLabel} onCopy={action => operation.run(action)} onAnswerQuestions={answerQuestions} />
          )}
          <ToolConfirmationCard
            projectId={activeProject?.id ?? null}
            refreshKey={confirmTick}
            disabled={busy}
            onDecided={() => setConfirmTick(tick => tick + 1)}
            onResumed={() => operation.run(async () => {
              if (!activeProject) return;
              setStageLabel('正在刷新继续生成的结果…');
              try {
                await applyDetail(await studioApi.getProject(activeProject.id));
              } finally { setStageLabel(''); }
            })}
          />
          <BuildTerminal events={terminal.events} running={terminal.running} error={terminal.error} />
          {activeProject && latestIterationId != null && (
            <CheckpointResume
              projectId={activeProject.id}
              iterationId={latestIterationId}
              disabled={busy}
              onCompleted={() => operation.run(async () => {
                setStageLabel('正在刷新恢复结果…');
                try {
                  await applyDetail(await studioApi.getProject(activeProject.id));
                } finally { setStageLabel(''); }
              })}
            />
          )}
          {activeProject && currentVersion && (
            <div className="border-t border-line bg-paper px-4 py-2">
              <div className="mx-auto flex w-full max-w-[720px] items-center gap-2">
                <input
                  value={revision}
                  onChange={event => { if (!operation.busy) setRevision(event.target.value); }}
                  onKeyDown={event => { if (event.key === 'Enter' && !operation.busy && revision.trim()) submitRevision(); }}
                  placeholder="对当前成品提修改意见，例如：把标题改成红色"
                  aria-label="修改意见"
                  disabled={busy || models.length === 0}
                  className="min-w-0 flex-1 rounded-md border border-line-strong bg-canvas px-3 py-2 text-[13px] leading-[1.5] text-ink placeholder:text-ink-faint outline-none transition-colors focus:border-ink-faint disabled:opacity-60"
                />
                <button
                  type="button"
                  onClick={submitRevision}
                  disabled={!revision.trim() || busy || models.length === 0}
                  className="inline-flex h-9 shrink-0 items-center rounded-md bg-brand px-3 text-[12.5px] font-medium text-white transition-colors hover:bg-[#A93A0A] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  生成修改
                </button>
              </div>
            </div>
          )}
          <RequirementComposer
            value={requirement}
            onChange={value => { if (!operation.busy && models.length > 0) setRequirement(value); }}
            onSubmit={submitRequirement}
            busy={busy}
            disabled={busy || models.length === 0}
            placeholder={models.length === 0 ? '请先在设置中添加 API Key' : activeProject ? '继续输入，例如：增加备注' : '输入需求，例如：记录饮水'}
            models={models}
            profile={profile}
            onProfileChange={value => { if (!operation.busy) setProfile(value); }}
            suggestions={!messages.length && models.length > 0 ? SUGGESTIONS : []}
            hint={models.length === 0 ? '添加 API Key 后才能输入并生成。' : activeProject && currentVersion ? '自动判断会保留当前成品；也可显式选择新增功能或修改当前成品。生成的修改先落在草稿，存为版本后才进入版本列表。' : '先取得计划，确认后保存 HTML 与草稿。'}
            changeIntent={changeIntent}
            onChangeIntent={value => { if (!operation.busy) setChangeIntent(value); }}
            showChangeIntent={Boolean(activeProject && currentVersion)}
          />
        </section>
        <div className={cn('min-h-0 min-w-0 flex-1 overflow-hidden lg:flex', mobileTab === 'preview' ? 'flex' : 'hidden')}>
          {editing && artifactHtml ? (
            <ArtifactEditor
              initialHtml={artifactHtml}
              busy={busy}
              readOnly={busy}
              onSave={submitEdit}
              onCancel={() => { setEditing(false); setContractError(null); }}
              onDiscard={editBaseline ? discardEdit : undefined}
              discardTargetLabel={editBaseline?.label}
              onOpenContract={editBaseline ? () => setContractOpen(true) : undefined}
              contractChangeCount={pendingContractPatch?.operations.length ?? 0}
              contractError={contractError}
            />
          ) : (
            <ArtifactPreview html={artifactHtml} previewUrl={previewUrl} title={activeProject?.name || '原型'} busy={busy} stageLabel={stageLabel} versions={versions} currentVersion={currentVersion} activeVersion={activeVersion} hasHistory={versions.length > 0 || drafts.length > 0} onRestore={restoreVersion} onSaveVersion={activeProject ? saveCurrentVersion : undefined} restoring={busy} onAction={action => operation.run(action)} onEdit={() => startEditing(currentVersion)} onShowVersions={() => setVersionsOpen(true)} />
          )}
        </div>
      </div>
      <VersionHistoryDialog
        open={versionsOpen}
        projectId={activeProject?.id ?? 0}
        versions={versions}
        drafts={drafts}
        currentVersionId={currentVersion?.id ?? null}
        busy={busy}
        onClose={() => setVersionsOpen(false)}
        onRestore={version => { setVersionsOpen(false); restoreVersion(version); }}
        onRiskPublished={() => {
          const projectId = activeProject?.id;
          if (!projectId) return;
          void operation.run(async () => {
            setStageLabel('正在刷新项目版本…');
            try { await applyDetail(await studioApi.getProject(projectId)); }
            finally { setStageLabel(''); }
          });
        }}
        onUnverifiedConfirmed={() => {
          const projectId = activeProject?.id;
          if (!projectId) return;
          void operation.run(async () => {
            setStageLabel('正在刷新确认后的版本…');
            try { await applyDetail(await studioApi.getProject(projectId)); }
            finally { setStageLabel(''); }
          });
        }}
        onManualFix={detail => {
          setArtifactHtml(detail.artifact_html ?? null);
          setCurrentVersion(detail);
          setActiveVersion(detail.internal_version_no ?? null);
          setPreviewUrl(null);
          setVersionsOpen(false);
          startEditing(detail);
        }}
        onRemoveRegressionAssertions={async (detail, assertionIds) => {
          const projectId = detail.project_id;
          setVersionsOpen(false);
          await operation.run(async () => {
            setStageLabel('正在删除回归断言并重新验收…');
            try {
              await executeChange({
                projectId,
                requirement: detail.requirement || detail.revision_note || '删除回归断言并重新验收',
                planSummary: detail.plan_summary || '',
                profileKey: profile,
                baseVersionId: detail.previous_version?.id,
                revisionNote: detail.revision_note || undefined,
                generationMode: 'manual_edit',
                html: detail.artifact_html ?? undefined,
                note: '删除回归断言后重新验收',
                removeAssertionIds: assertionIds,
                confirmAssertionRemoval: true,
              });
              await applyDetail(await studioApi.getProject(projectId));
            } finally { setStageLabel(''); }
          });
        }}
      />
      <ContractEditorDialog
        open={contractOpen && Boolean(activeProject) && editBaseline != null}
        projectId={activeProject?.id ?? 0}
        versionId={editBaseline?.id ?? null}
        busy={busy}
        error={contractError}
        onClose={() => setContractOpen(false)}
        onApply={patch => {
          setPendingContractPatch(patch.operations.length ? patch : null);
          setContractError(null);
          setContractOpen(false);
        }}
      />
    </main>
  </div>;
}
