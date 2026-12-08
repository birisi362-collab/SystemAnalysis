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
