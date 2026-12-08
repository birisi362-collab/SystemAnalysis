import React, { useEffect, useState } from "react";
import { readableText } from "./review-labels.js";
import { api } from "./workspace-ui.jsx";
import { reviewSectionStatus, reviewSectionCounts } from "./review-status.js";
import { tokenValue, tokenTotal, callPhase } from "./transport-metrics.js";

const format = (value) =>
  Number.isFinite(value) ? value.toLocaleString("tr-TR") : "Kayıt yok";

function TransportCall({ call, index, project }) {
  return (
    <div className="review-call">
      <h4>
        HTTP denemesi {index + 1} · {callPhase(call.phase)}
      </h4>
      <p>Model: {call.served_model || call.settings?.model || "Kayıt yok"}</p>
      <p>Servis: {call.settings?.endpoint || "Kayıt yok"}</p>
      {call.started_at && (
        <p>
          İstek başlangıcı: {new Date(call.started_at).toLocaleString("tr-TR")}
        </p>
      )}
      <p>
        HTTP: {call.http_status ?? "Yanıt durumu alınmadı"} · Süre:{" "}
        {format(call.seconds ?? call.http_seconds)} saniye
      </p>
      <p>
        Girdi: {tokenValue(call.usage?.prompt_tokens)} token · Çıktı:{" "}
        {tokenValue(call.usage?.completion_tokens)} token
      </p>
      <p>
        Gönderilen metin: {format(call.input_chars)} karakter · UTF-8:{" "}
        {format(call.input_utf8_bytes)} bayt
      </p>
      <p>
        Çıktı sınırı: {format(call.settings?.max_tokens)} token · Süre sınırı:{" "}
        {format(call.settings?.timeout)} saniye
      </p>
      {call.failure_stage && (
        <p>Kesilmeden önceki aşama: {callPhase(call.failure_stage)}</p>
      )}
      {call.header_seconds !== undefined && (
        <p>
          HTTP başlıklarının alınmasına kadar: {format(call.header_seconds)}{" "}
          saniye
        </p>
      )}
      {call.http_seconds !== undefined && (
        <p>
          Tam HTTP yanıtının alınmasına kadar: {format(call.http_seconds)}{" "}
          saniye
        </p>
      )}
      {call.settings?.stream && (
        <>
          <p>Yanıt akışı istendi (SSE).</p>
          {[
            ["first_event_seconds", "İlk akış olayı"],
            ["first_reasoning_seconds", "İlk düşünme parçası"],
            ["first_content_seconds", "İlk görünür yanıt"],
          ].map(([key, label]) => (
            <p key={key}>
              {label}:{" "}
              {Number.isFinite(call[key])
                ? `${format(call[key])} saniye`
                : "Alınmadı"}
            </p>
          ))}
        </>
      )}
      {call.retry_delay_seconds !== undefined && (
        <p>
          Yeniden deneme beklemesi: {format(call.retry_delay_seconds)} saniye
        </p>
      )}
      {call.exception_type && <p>Bağlantı hata türü: {call.exception_type}</p>}
      {call.transport_message && (
        <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
          {readableText(call.transport_message, project)}
        </pre>
      )}
      {call.error_code && <p>Uygulama kodu: {call.error_code}</p>}
      {call.finish_reason && <p>Model bitiş nedeni: {call.finish_reason}</p>}
      {call.provider_code !== undefined && (
        <p>Sağlayıcı hata kodu: {call.provider_code}</p>
      )}
      {call.provider_type && <p>Sağlayıcı hata türü: {call.provider_type}</p>}
      {call.request_id && <p>Sunucu istek kimliği: {call.request_id}</p>}
      {call.usage?.completion_tokens_details?.reasoning_tokens !==
        undefined && (
        <p>
          Düşünme tokenı:{" "}
          {tokenValue(call.usage.completion_tokens_details.reasoning_tokens)}
        </p>
      )}
      {call.provider_message && (
        <>
          <b>Sağlayıcının açıklaması</b>
          <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
            {readableText(call.provider_message, project)}
          </pre>
        </>
      )}
    </div>
  );
}

export function ReviewDiagnostics({ job, project }) {
  const [detail, setDetail] = useState(null),
    [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    let timer;
    setDetail(null);
    setError("");
    const read = () =>
      api(`/jobs/${job.id}/diagnostics`)
        .then((value) => {
          if (active) {
            setDetail(value);
            setError("");
            if (["queued", "running"].includes(value.status))
              timer = setTimeout(read, 1500);
          }
        })
        .catch((e) => {
          if (active) setError(e.message);
        });
    read();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [job.id, job.status]);
  if (error)
    return (
      <div className="drawer-body" role="alert">
        {error}
      </div>
    );
  if (!detail) return <div className="drawer-body">Ayrıntılar açılıyor…</div>;
  const report = detail.review_report;
  return (
    <div className="drawer-body review-diagnostics">
      <p>{readableText(detail.message, project)}</p>
      {detail.mode !== "assistant" && (
        <p>
          Bu ekran incelemenin kapsamını ve model yanıtının kabul durumunu
          gösterir. Kabul edilmeyen çıktılar tasarım hatası olarak bulgu
          listesine eklenmez. Ret nedenlerini aşağıda görebilirsiniz.
        </p>
      )}
      <p>
        Token sayıları yalnızca sağlayıcının bildirdiği kullanımdır. Yanıt
        alınmadığında gerçek girdi/çıktı tokenı bilinemeyebilir; karakter ve
        bayt sayıları token tahmini değildir.
      </p>
      <dl className="review-metrics">
        {detail.mode !== "assistant" && (
          <div>
            <dt>Yeni eklenen bulgu</dt>
            <dd>{format(detail.added_findings)}</dd>
          </div>
        )}
        {detail.mode !== "assistant" && (
          <div>
            <dt>Kabul edilmeyen bulgu / öneri</dt>
            <dd>{format(detail.excluded_findings)}</dd>
          </div>
        )}
        <div>
          <dt>HTTP denemesi (yeniden denemeler dahil)</dt>
          <dd>{format(detail.transport_attempts ?? detail.calls)}</dd>
        </div>
        <div>
          <dt>Her çağrı için çıktı sınırı</dt>
          <dd>{format(detail.max_tokens)}</dd>
        </div>
        <div>
          <dt>Toplam girdi tokenı</dt>
          <dd>{tokenTotal(detail, "prompt_tokens")}</dd>
        </div>
        <div>
          <dt>Toplam çıktı tokenı</dt>
          <dd>{tokenTotal(detail, "completion_tokens")}</dd>
        </div>
      </dl>
      {!report && !detail.transport_calls?.length && (
        <p>
          Bu eski kayıtta ayrıntılı teşhis tutulmamış. Yeni değerlendirmelerde
          bölüm ve bulgu bazında nedenler saklanacak.
        </p>
      )}
      {detail.error_code && (
        <p>
          Hata kodu: <code>{detail.error_code}</code>
        </p>
      )}
      {!!detail.transport_calls?.length && (
        <section>
          <h3>Model bağlantısı ve HTTP denemeleri</h3>
          {detail.transport_calls.map((call, i) => (
            <TransportCall key={i} call={call} index={i} project={project} />
          ))}
        </section>
      )}
      {report?.sections?.length > 0 && (
        <>
          <h3>İnceleme kapsamı ve yanıt durumu</h3>
          {report.sections.map((section, index) => (
            <details key={index}>
              <summary>
                Kapsam: {readableText(section.label, project)} ·{" "}
                {reviewSectionStatus(section)}
              </summary>
              {section.message && (
                <p>{readableText(section.message, project)}</p>
              )}
              {section.error_code && (
                <p>
                  Hata kodu: <code>{section.error_code}</code>
                </p>
              )}
              {reviewSectionCounts(section) && (
                <p>{reviewSectionCounts(section)}</p>
              )}
              {(section.transport || []).map((call, i) => (
                <div key={i} className="review-call">
                  <p>
                    Girdi: {format(call.usage?.prompt_tokens)} · Çıktı:{" "}
                    {format(call.usage?.completion_tokens)} · Sınır:{" "}
                    {format(call.settings?.max_tokens)}
                  </p>
                  <p>
                    Model:{" "}
                    {call.served_model || call.settings?.model || "Kayıt yok"} ·
                    Bitiş:{" "}
                    {call.finish_reason || call.error_code || "Kayıt yok"}
                  </p>
                  {call.usage?.completion_tokens_details?.reasoning_tokens !==
                    undefined && (
                    <p>
                      Düşünme tokenı:{" "}
                      {format(
                        call.usage.completion_tokens_details.reasoning_tokens,
                      )}
                    </p>
                  )}
                  {call.provider_message && (
                    <p>
                      Sağlayıcının açıklaması:{" "}
                      {readableText(call.provider_message, project)}
                    </p>
                  )}
                </div>
              ))}
            </details>
          ))}
        </>
      )}
      {report?.excluded?.length > 0 && (
        <>
          <h3>Kabul edilmeyen model çıktıları</h3>
          <p>
            Diğer geçerli bulgular korunur. Bu bölümdeki çıktı bir mühendislik
            hatası olarak işaretlenmez.
          </p>
          {report.excluded.map((item, index) => (
            <details key={index}>
              <summary>{readableText(item.title, project)}</summary>
              <p>{readableText(item.message, project)}</p>
              <p>
                {readableText(item.section, project)} · <code>{item.code}</code>
              </p>
              <details>
                <summary>Ret nedenleri</summary>
                {item.problems?.map((problem, i) => (
                  <p key={i}>{readableText(problem.message, project)}</p>
                ))}
                {item.detail && <p>{readableText(item.detail, project)}</p>}
              </details>
            </details>
          ))}
        </>
      )}
      {detail.failure_detail && (
        <details>
          <summary>Uygulama hata ayrıntısı</summary>
          <p>{readableText(detail.failure_detail.message, project)}</p>
        </details>
      )}
      <p className="micro">
        Çıktı tokenı, sağlayıcıya göre düşünme tokenlarını da içerebilir.
        Toplamlar bütün çağrılar içindir; sınır her çağrıya ayrı uygulanır.
      </p>
      <a href={`/api/jobs/${job.id}/diagnostics?download=true`}>
        Teşhis kaydını indir (JSON)
      </a>
    </div>
  );
}
