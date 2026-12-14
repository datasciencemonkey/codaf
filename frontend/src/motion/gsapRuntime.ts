/**
 * The only module that statically imports `gsap`. `gsapMotion.ts` pulls it in through a dynamic
 * `import()` so GSAP ships as its own lazy chunk and never weighs on the main entry bundle.
 */
export { gsap } from "gsap";
