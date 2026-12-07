import React from "react";
import { Button } from "./workspace-ui.jsx";
import { readableText, sourceName } from "./review-labels.js";

const reviewKinds = {
  explicit_deferment: "Açıkça ertelenmiş karar",
  coverage_gap: "TİD’de yanıtı bulunamayan konu",
  ambiguous: "Belirsiz ifade",
  assumption: "Doğrulanacak varsayım",
  design_freedom: "Tasarım ekibine bırakılabilecek karar",
};
const priorities = { critical: "Kritik", high: "Yüksek", normal: "Normal" };

export function DesignReviewPanel({ project, onAssistant }) {
  const { analysis, assumption_records } = project.state;
  const findings = project.topics.filter(
    (topic) => topic.status !== "completed",
  );
  const assumptions = assumption_records.filter(
    (record) => record.stale || ["pending", "waiting"].includes(record.status),
  );
  const candidates = [
    ...findings.map((topic) => ({
      key: topic.id,
      title: topic.title,
      detail: topic.description,
      status:
        topic.status === "reopened" ? "Yeniden açılan bulgu" : "Açık bulgu",
      priority: topic.priority === "high" ? "Yüksek öncelik" : "",
      selection: { topic_id: topic.id },
      prompt:
        "Seçili bulgunun güncel TİD dayanağını ve karara bağlanması gereken noktayı incele.",
    })),
    ...assumptions.map((record) => ({
      key: record.id,
      title: record.text,
      detail: record.stale_reason || record.rationale,
      status: record.stale ? "Yeniden incelenecek varsayım" : "Açık varsayım",
      selection: { assumption_id: record.id },
      prompt:
        "Seçili varsayımın dayanağını, yanlış çıkarsa etkisini ve nasıl doğrulanabileceğini incele.",
    })),
    ...[
      ...new Set([
        ...(analysis.open_questions || []),
        ...(analysis.missing_information || []),
      ]),
    ].map((text, index) => ({
      key: `question-${index}`,
      title: text,
      status: "Önceki analizde açık kalan konu",
      selection: { open_topic: text },
      prompt:
        "Seçili konunun güncel TİD’de yanıtı olup olmadığını ve hangi kararı etkilediğini incele.",
    })),
  ];
  const draft = (message, selection = null) =>
    onAssistant({ mode: "design_review", message, selection });

  return (
    <section
      className="design-review-workspace"
      aria-label="Tasarım incelemesi"
    >
      <header className="page-toolbar">
        <div>
          <h1>Tasarım İncelemesi</h1>
          <p>
            TİD’deki açık kararları, varsayımları ve tasarım seçeneklerini
            inceleyin.
          </p>
        </div>
        <Button
          className="primary"
          onClick={() =>
            draft(
              "Çalışma TİD’ini incele ve kararı en çok etkileyen açık konuları önceliklendir. Açıkça ertelenen kararları, tasarım serbestliğini ve yanıtı bulunamayan konuları ayırt et.",
            )
          }
        >
          Genel inceleme hazırla
        </Button>
      </header>
      <div className="design-review-agenda">
        <h2>İnceleme gündemi</h2>
        {candidates.length ? (
          candidates.map((item) => (
            <article className="assumption-card" key={item.key}>
              <small>
                {item.status}
                {item.priority && ` · ${item.priority}`}
              </small>
              <h3>{readableText(item.title, project)}</h3>
              {item.detail && <p>{readableText(item.detail, project)}</p>}
              <Button onClick={() => draft(item.prompt, item.selection)}>
                Bu konuyu incele
              </Button>
            </article>
          ))
        ) : (
          <p className="empty-state">
            Gündemde açık konu görünmüyor. TİD’i taramak için genel inceleme
            başlatabilirsiniz.
          </p>
        )}
      </div>
    </section>
  );
}

export function DesignReviewCards({ turn, project, onFollowUp }) {
  const current = !turn.imported && turn.version === project.version;
  const readable = (text) => readableText(text, project);
  return (
    <div className="design-review-cards">
      {!current && (
        <p className="notice amber">
          Bu inceleme önceki proje durumuna ait. Güncel TİD için incelemeyi
          yenileyin.
        </p>
      )}
      {turn.result.review_points.map((point, index) => (
        <article className="design-review-card" key={index}>
          <small>
            {priorities[point.priority]} · {reviewKinds[point.kind]}
          </small>
          <h4>{readable(point.title)}</h4>
          <dl>
            <dt>TİD dayanağı</dt>
            {point.citations.length > 0 ? (
              <dd>
                {point.citations.map((citation, i) => (
                  <blockquote key={i}>
                    <b>
                      {current
                        ? `Çalışma TİD’i · ${sourceName(project, citation.source_id)}`
                        : "İnceleme sırasında alınan TİD alıntısı"}
                    </b>
                    <p>{citation.quote}</p>
                  </blockquote>
                ))}
              </dd>
            ) : (
              <dd>Bu kart için doğrulanmış alıntı bulunmuyor.</dd>
            )}
            <dt>Açık tasarım kararı</dt>
            <dd>{readable(point.gap)}</dd>
            <dt>Karara etkisi</dt>
            <dd>{readable(point.impact)}</dd>
            <dt>Netleştirilecek soru</dt>
            <dd>{readable(point.question)}</dd>
            {point.principle && (
              <>
                <dt>Benzer sistemden çalışma prensibi · Genel benzetme</dt>
                <dd>{readable(point.principle)}</dd>
              </>
            )}
            {point.options.length > 0 && (
              <>
                <dt>Değerlendirilebilecek seçenekler</dt>
                <dd>
                  <ul>
                    {point.options.map((option, i) => (
                      <li key={i}>{readable(option)}</li>
                    ))}
                  </ul>
                </dd>
              </>
            )}
            <dt>Sonraki adım</dt>
            <dd>{readable(point.next_step)}</dd>
          </dl>
          {current && (
            <Button onClick={() => onFollowUp(point, turn.selection)}>
              Bu konuyu sürdür
            </Button>
          )}
        </article>
      ))}
    </div>
  );
}
