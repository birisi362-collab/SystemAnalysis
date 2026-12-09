import React, { useMemo, useState } from "react";
import { api, Button, Field } from "./workspace-ui.jsx";
import { readableText, sourceName } from "./review-labels.js";

function QuestionDetails({ question, format, sourceLabel }) {
  return (
    <>
      <p>{format(question.rationale)}</p>
      <b>TİD dayanağı</b>
      {question.evidence.map((entry, index) => (
        <blockquote key={index}>
          <small>{sourceLabel(entry.requirement_id)}</small>
          <p>{entry.quote}</p>
        </blockquote>
      ))}
      {question.analogy && (
        <div className="design-turn-point">
          <b>Benzer sistemden çalışma prensibi</b>
          <p>{format(question.analogy)}</p>
        </div>
      )}
    </>
  );
}

export function InitialDesignPlan({ job, modelSettings, onJob }) {
  const { plan, source_labels: sourceLabels, validation_notes: validationNotes = [] } = job.design_plan;
  const { architecture } = plan;
  const canDraw = architecture.components.some((unit) => unit.evidence.length);
  const [notes, setNotes] = useState("");
  const [selections, setSelections] = useState({});
  const [working, setWorking] = useState(false);
  const [error, setError] = useState("");
  const names = useMemo(
    () => new Map(architecture.components.map((item) => [item.id, item.name])),
    [architecture],
  );
  const labelContext = useMemo(
    () => ({
      source_labels: sourceLabels,
      original: { architecture, source_catalog: [] },
      state: { architecture },
    }),
    [sourceLabels, architecture],
  );
  const format = (value) => readableText(value, labelContext);
  const evidenceLabel = (evidence) =>
    evidence.length
      ? [...new Set(evidence.map((entry) => sourceLabels?.[entry.requirement_id]))]
          .filter(Boolean)
          .join(", ")
      : "Tasarım önerisi";
  const choices = plan.questions.flatMap((question) => {
    const option = question.options[selections[question.id]];
    return option
      ? [`“${format(question.question)}” için seçimim “${format(option.label)}”.`]
      : [];
  });
  const feedback = [...choices, notes.trim()].filter(Boolean).join("\n");
  const submit = async (revise) => {
    setWorking(true);
    setError("");
    try {
      onJob(
        await api("/analysis", {
          ...modelSettings.getSettings(job.profile),
          plan_job_id: job.id,
          plan_first: revise,
          ...(revise && { plan_feedback: feedback.trim() }),
        }),
      );
    } catch (e) {
      setError(e.message);
    } finally {
      setWorking(false);
    }
  };
  return (
    <div className="drawer-body initial-design">
      <p className="micro">{job.input_name}</p>
      <p>{format(plan.summary)}</p>
      {!canDraw && (
        <p className="notice amber">
          İlk çizim için TİD dayanağı olan en az bir birim gerekli. İlgili TİD
          maddelerini belirterek planı güncelleyebilirsiniz.
        </p>
      )}
      {validationNotes.length > 0 && (
        <details className="initial-question">
          <summary>Doğrulama notları · {validationNotes.length}</summary>
          <ul>
            {validationNotes.map((note) => <li key={note}>{format(note)}</li>)}
          </ul>
        </details>
      )}
      <h3>İlk şemada yer alacak birimler</h3>
      {architecture.components.length ? (
        <ul>
          {architecture.components.map((item) => (
            <li key={item.id}>
              <strong>{item.name}</strong>
              {item.description && <span> · {format(item.description)}</span>}
              <small> · {evidenceLabel(item.evidence)}</small>
            </li>
          ))}
        </ul>
      ) : (
        <p>İlk çizim için belirlenmiş birim yok.</p>
      )}
      {architecture.connections.length > 0 && (
        <>
          <h3>İlk şemada yer alacak bağlantılar</h3>
          <ul>
            {architecture.connections.map((edge) => (
              <li key={edge.id}>
                {names.get(edge.source)}{" "}
                {edge.direction === "bidirectional" ? "↔" : "→"}{" "}
                {names.get(edge.target)}
                {(edge.label || edge.protocol) && (
                  <span> · {format(edge.label || edge.protocol)}</span>
                )}
                <small> · {evidenceLabel(edge.evidence)}</small>
              </li>
            ))}
          </ul>
        </>
      )}
      {architecture.assumptions.length > 0 && (
        <>
          <h3>İlk taslaktaki varsayımlar</h3>
          <ul>
            {architecture.assumptions.map((assumption, index) => (
              <li key={index}>{format(assumption)}</li>
            ))}
          </ul>
        </>
      )}
      {plan.questions.length > 0 && (
        <>
          <h3>Açık tasarım kararları</h3>
          <p>Şimdi yanıtlayabilir veya ilk şemada açık bırakabilirsiniz.</p>
          {plan.questions.map((question) => (
            <details className="initial-question" key={question.id}>
              <summary>{format(question.question)}</summary>
              <QuestionDetails
                {...{ question, format }}
                sourceLabel={(id) => sourceLabels?.[id]}
              />
              {question.options.map((option, index) => (
                <div className="design-option" key={index}>
                  <Button
                    disabled={working}
                    aria-pressed={selections[question.id] === index}
                    onClick={() =>
                      setSelections((previous) => ({
                        ...previous,
                        [question.id]: previous[question.id] === index ? undefined : index,
                      }))
                    }
                  >
                    {format(option.label)}
                  </Button>
                  <span>{format(option.consequence)}</span>
                </div>
              ))}
            </details>
          ))}
        </>
      )}
      <Field label="Modelin çizim planında neyi değiştirmesini istersiniz?">
        <textarea
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
          maxLength={Math.max(0, 4999 - choices.join("\n").length)}
          rows={3}
          disabled={working}
        />
      </Field>
      {error && <p className="banner error" role="alert">{error}</p>}
      <div className="design-reply-actions">
        <Button disabled={working || !feedback || feedback.length > 5000} onClick={() => submit(true)}>
          Planı güncelle
        </Button>
        <Button
          className="primary"
          disabled={working || !!feedback || !canDraw}
          onClick={() => submit(false)}
        >
          Onayla ve ilk şemayı oluştur
        </Button>
      </div>
    </div>
  );
}

export function PlannedDecisions({ project, context, onChoose, onDesign, disabled }) {
  const questions = project.original.run_metadata?.approved_design_plan?.questions;
  if (!questions?.length) return null;
  return (
    <div className="initial-design design-decisions">
      <h3>Çizim planındaki kararlar</h3>
      {questions.map((question, index) => {
        const topic = project.topics.find(
          (item) => item.finding_id === `design-question-${index}`,
        );
        if (!topic) return null;
        const format = (value) => readableText(value, project);
        const closed = topic.status === "completed";
        return (
          <details
            className="initial-question"
            key={topic.id}
            open={context?.topic_id === topic.id || undefined}
          >
            <summary>
              {format(question.question)}
              {closed && <small> · Karar verildi</small>}
            </summary>
            <QuestionDetails
              {...{ question, format }}
              sourceLabel={(id) => sourceName(project, id, true)}
            />
            {closed ? (
              <>
                {topic.decision?.note && (
                  <p><strong>Seçim</strong> · {format(topic.decision.note)}</p>
                )}
                <Button
                  disabled={disabled}
                  onClick={() =>
                    onDesign({
                      mode: "tid",
                      selection: { source_id: question.evidence[0].requirement_id },
                      message: `“${format(question.question)}” kararı için “${format(topic.decision?.note || "")}” seçimini TİD maddesi değişikliği olarak öner.`,
                    })
                  }
                >
                  TİD ifadesi öner
                </Button>
              </>
            ) : (
              <>
                {question.options.map((option, optionIndex) => (
                  <div className="design-option" key={optionIndex}>
                    <Button
                      disabled={disabled}
                      onClick={() => onChoose(topic, index, optionIndex, option)}
                    >
                      {format(option.label)}
                    </Button>
                    <span>{format(option.consequence)}</span>
                  </div>
                ))}
                <Button
                  disabled={disabled}
                  onClick={() =>
                    onDesign({
                      mode: "design_proposal",
                      selection: { topic_id: topic.id },
                      message: `“${format(question.question)}” için tasarım kararım:\n`,
                    })
                  }
                >
                  Diğer · Açıklama yaz
                </Button>
              </>
            )}
          </details>
        );
      })}
    </div>
  );
}
