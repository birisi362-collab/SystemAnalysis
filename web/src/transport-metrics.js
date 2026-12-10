export const tokenValue = (value) =>
  Number.isFinite(value)
    ? value.toLocaleString("tr-TR")
    : "Sağlayıcı bildirmedi";

export function tokenTotal(detail, key) {
  const value = tokenValue(detail.token_usage?.[key]);
  const reported = detail.token_usage_coverage?.[key];
  const total = detail.transport_attempts;
  return Number.isFinite(detail.token_usage?.[key]) &&
    Number.isFinite(reported) &&
    reported < total
    ? `${value} (${reported}/${total} denemede bildirildi; toplam eksik)`
    : value;
}

export const callPhase = (phase) =>
  ({
    starting_worker: "Bağlantı işlemi başlatılıyor",
    waiting_response: "HTTP yanıtı bekleniyor",
    reading_response: "HTTP başlıkları geldi, yanıt gövdesi bekleniyor",
    reading_stream: "Model yanıt akışı okunuyor",
    response_received: "HTTP yanıtı alındı",
    parsing_response: "Model yanıtı işleniyor",
    retry_wait: "Yeniden deneme bekleniyor",
    completed: "Tamamlandı",
    failed: "Başarısız",
  })[phase] ||
  phase ||
  "Kayıt yok";
