// 뉴스 봐 - 웹 푸시 설정
//
// VAPID 공개 열쇠 (웹 푸시를 "우리 서버가 보낸 것"으로 확인하는 열쇠의 공개 쪽).
// 공개 열쇠는 비밀이 아닙니다 - 브라우저가 구독을 만들 때 그대로 씁니다.
// 짝이 되는 "비밀 열쇠"는 발송 스크립트(GitHub Actions 비밀값)에만 두고, 여기에는 절대 넣지 마세요.
// 이 값을 바꾸면 기존 구독은 앱을 다시 열 때 자동으로 새로 만들어집니다 (js/push.js).
//
// 근거: docs/design/03_기능명세서.md FR-04-1, 07_API명세서.md 2-7

export const VAPID_PUBLIC_KEY =
  "BHQP46p7soX4t_l4z7_7YsKnyHYakwzrCXdOdQWwLf4my9KHQqv7CADfNNwtc-q7V14MP9WcGXcEaHL0a9HF2Tw";
