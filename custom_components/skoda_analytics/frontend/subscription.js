// The subscription of the page: begun again after every reconnection (LOG-06).

export class Subscription {
  #type;
  #on;
  #connection = null;
  #pending = null;
  #ready = () => this.start();

  /** `on` holds `start` (load everything), `event` and `fail`. */
  constructor(type, on) {
    this.#type = type;
    this.#on = on;
  }

  connect(connection) {
    this.#connection?.removeEventListener("ready", this.#ready);
    this.#connection = connection;
    connection.addEventListener("ready", this.#ready);
    this.start();
  }

  disconnect() {
    this.#connection?.removeEventListener("ready", this.#ready);
    this.#end();
  }

  start() {
    this.#end();
    const pending = this.#connection.subscribeMessage(
      (event) => this.#on.event(event),
      { type: this.#type },
      { resubscribe: false },
    );
    this.#pending = pending;
    pending.catch((error) => {
      if (this.#pending === pending) this.#on.fail(error);
    });
    this.#on.start();
  }

  #end() {
    const pending = this.#pending;
    this.#pending = null;
    pending?.then((end) => end()).catch(() => {});
  }
}
