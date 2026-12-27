import { keepWarm } from './keep-warm.js';

// The runtime only accepts handlers as exports here, so the logic is separate.
export default {
  async scheduled() {
    await keepWarm();
  },
};
