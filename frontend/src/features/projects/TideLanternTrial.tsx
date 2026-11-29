import { authorTrialGuidePath } from "../help/authorTrialGuide";
import "./guided-story-sample.css";

export default function TideLanternTrial() {
  return <section className="guidedStorySample" aria-label="原创样例《潮灯馆》">
    <header className="guidedStorySampleHead">
      <div>
        <h2>《潮灯馆》完整试用</h2>
        <p>体验按活动整理资料、核对用稿和修订复检。可在指南中下载原创稿件，无需登录。</p>
      </div>
      <div className="guidedStorySampleAction">
        <div className="guidedStorySampleGuideActions">
          <a href={authorTrialGuidePath} target="_blank" rel="noopener noreferrer">打开《潮灯馆》指南（新标签页）</a>
        </div>
      </div>
    </header>
  </section>;
}
