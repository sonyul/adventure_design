// 뉴스 봐 - Firebase 설정 (웹앱용)
//
// 지금은 비어 있는 "자리표시" 값입니다. apiKey 가 비어 있으면 앱은
// sample/edition.json 을 읽는 "시연 모드"로 움직입니다.
//
// ▶ 실제 Firebase 데이터로 바꾸는 방법 (5분)
//   1. https://console.firebase.google.com 에서 우리 프로젝트를 엽니다.
//   2. 톱니바퀴(프로젝트 설정) → "일반" 탭 → 아래 "내 앱"에서 웹 앱(</> 모양)을 추가합니다.
//      (이미 있으면 그 웹 앱을 고릅니다.) 호스팅 설정은 건너뛰어도 됩니다.
//   3. 화면에 나오는 firebaseConfig 값을 아래 칸에 그대로 옮겨 적습니다.
//   4. Authentication → 로그인 방법 → "익명"을 사용 설정합니다.
//   5. 앱을 한 번 열고, 화면 아래 UID 를 확인해 Firestore 보안 규칙의
//      OWNER_UID_HERE 자리에 넣습니다. (자세한 방법은 webapp/README.md)
//
// 이 값들은 비밀번호가 아닙니다(웹 앱 설정은 원래 브라우저에 공개됨).
// 남이 데이터를 못 읽게 막는 일은 Firestore 보안 규칙(주인 UID만 허락)이 합니다.
// 다만 서비스 계정 열쇠(비밀 키 JSON)는 절대 여기에 넣지 마세요.

export const firebaseConfig = {
  apiKey: "AIzaSyChna2FIk6cjNYnRnNY6QjiiO8utzLGdLA",
  authDomain: "news-bwa.firebaseapp.com",
  projectId: "news-bwa",
  storageBucket: "news-bwa.firebasestorage.app",
  messagingSenderId: "877673469509",
  appId: "1:877673469509:web:4fbb4fe0f34e5830ed752c"
};
