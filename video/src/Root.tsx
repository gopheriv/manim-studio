import { Composition } from "remotion";
import { Math2MotionReel } from "./Composition";
import { duration, fps } from "./cues";

export const RemotionRoot: React.FC = () => {
  return (
    <Composition
      id="Math2MotionReel"
      component={Math2MotionReel}
      width={1080}
      height={1920}
      fps={fps}
      durationInFrames={duration}
    />
  );
};
