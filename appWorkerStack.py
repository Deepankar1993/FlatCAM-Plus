
import threading
from multiprocessing import Pool

from PyQt6 import QtCore
from appWorker import Worker


class LazyPool:
    """multiprocessing.Pool that starts on first use (or start()), so spawning the worker processes
    does not compete with building the main window. Proxies the Pool methods FlatCAM uses."""

    def __init__(self, processes):
        self._processes = processes
        self._pool = None
        self._lock = threading.Lock()

    def start(self):
        with self._lock:
            if self._pool is None:
                self._pool = Pool(processes=self._processes)
        return self._pool

    def __getattr__(self, name):
        if name in ('terminate', 'join', 'close'):
            with self._lock:            # waits for a start already under way
                pool = self._pool
            # a pool that never started has nothing to stop
            return (lambda *args, **kwargs: None) if pool is None else getattr(pool, name)
        return getattr(self.start(), name)


class WorkerStack(QtCore.QObject):

    worker_task = QtCore.pyqtSignal(dict)               # 'worker_name', 'func', 'params'
    thread_exception = QtCore.pyqtSignal(object)

    def __init__(self, workers_number):
        super(WorkerStack, self).__init__()

        self.workers = []
        self.threads = []
        self.load = {}                                  # {'worker_name': tasks_count}

        # Create workers crew
        for i in range(0, workers_number):
            worker = Worker(self, 'Slogger-' + str(i))
            thread = QtCore.QThread()

            worker.moveToThread(thread)
            # worker.connect(thread, QtCore.SIGNAL("started()"), worker.run)
            thread.started.connect(worker.run)
            worker.task_completed.connect(self.on_task_completed)

            thread.start(QtCore.QThread.Priority.NormalPriority)

            self.workers.append(worker)
            self.threads.append(thread)
            self.load[worker.name] = 0

    def __del__(self):
        for thread in self.threads:
            thread.terminate()

    def add_task(self, task):
        worker_name = min(self.load, key=self.load.get)
        self.load[worker_name] += 1
        self.worker_task.emit({'worker_name': worker_name, 'fcn': task['fcn'], 'params': task['params']})

    def on_task_completed(self, worker_name):
        self.load[str(worker_name)] -= 1

    def quit(self):
        for thread in self.threads:
            thread.quit()
            # bounded wait: if a worker is stuck mid-task, don't block shutdown forever
            # (the OS reaps the thread when the process exits). Without a timeout a single
            # stuck task would keep the whole application process alive after the window closed.
            if not thread.wait(3000):
                try:
                    thread.terminate()
                    thread.wait(1000)
                except Exception:
                    pass
