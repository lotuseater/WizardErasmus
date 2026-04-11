import { spawn } from 'child_process';

export interface PythonBridgeRequest {
    pythonPath: string;
    modulePath: string;
    moduleName: string;
    functionName: string;
    args?: unknown[];
    kwargs?: Record<string, unknown>;
    env?: Record<string, string | undefined>;
    timeoutMs?: number;
}

const PYTHON_BRIDGE_CODE = [
    'import importlib',
    'import json',
    'import sys',
    'import traceback',
    '',
    'def main():',
    '    payload = json.load(sys.stdin)',
    '    sys.path.insert(0, payload["modulePath"])',
    '    try:',
    '        module = importlib.import_module(payload["moduleName"])',
    '        function = getattr(module, payload["functionName"])',
    '        result = function(*(payload.get("args") or []), **(payload.get("kwargs") or {}))',
    '        json.dump({"ok": True, "result": result}, sys.stdout, ensure_ascii=False, default=str)',
    '    except Exception as exc:',
    '        json.dump({',
    '            "ok": False,',
    '            "error": str(exc),',
    '            "traceback": traceback.format_exc(),',
    '        }, sys.stdout, ensure_ascii=False, default=str)',
    '        raise',
    '',
    'if __name__ == "__main__":',
    '    main()',
].join('\n');

async function runPythonFunctionOnce<T>(request: PythonBridgeRequest): Promise<T> {
    const timeoutMs = request.timeoutMs ?? 20000;

    return await new Promise<T>((resolve, reject) => {
        const child = spawn(request.pythonPath, ['-c', PYTHON_BRIDGE_CODE], {
            windowsHide: true,
            stdio: ['pipe', 'pipe', 'pipe'],
            env: {
                ...process.env,
                ...request.env,
                PYTHONIOENCODING: 'utf-8',
            },
        });

        let stdout = '';
        let stderr = '';
        let settled = false;

        const finish = (handler: () => void) => {
            if (settled) {
                return;
            }

            settled = true;
            clearTimeout(timer);
            handler();
        };

        const timer = setTimeout(() => {
            child.kill();
            finish(() => reject(new Error(`Python call to ${request.moduleName}.${request.functionName} timed out after ${timeoutMs}ms`)));
        }, timeoutMs);

        child.stdout.setEncoding('utf8');
        child.stderr.setEncoding('utf8');
        child.stdout.on('data', (chunk) => {
            stdout += chunk;
        });
        child.stderr.on('data', (chunk) => {
            stderr += chunk;
        });
        child.on('error', (error) => finish(() => reject(error)));
        child.on('close', () => {
            finish(() => {
                try {
                    const parsed = JSON.parse(stdout || '{}') as {
                        ok?: boolean;
                        result?: T;
                        error?: string;
                        traceback?: string;
                    };

                    if (parsed.ok) {
                        resolve(parsed.result as T);
                        return;
                    }

                    reject(new Error(parsed.traceback || parsed.error || stderr || `Python call to ${request.moduleName}.${request.functionName} failed.`));
                } catch (error) {
                    reject(new Error(stderr || (error instanceof Error ? error.message : String(error))));
                }
            });
        });

        child.stdin.write(JSON.stringify({
            modulePath: request.modulePath,
            moduleName: request.moduleName,
            functionName: request.functionName,
            args: request.args || [],
            kwargs: request.kwargs || {},
        }));
        child.stdin.end();
    });
}

export async function runPythonFunction<T>(request: PythonBridgeRequest): Promise<T> {
    const maxRetries = 3;
    const baseDelay = 500;

    for (let attempt = 1; attempt <= maxRetries; attempt++) {
        try {
            return await runPythonFunctionOnce<T>(request);
        } catch (error) {
            const isTimeout = error instanceof Error && error.message.includes('timed out');
            const isLastAttempt = attempt === maxRetries;

            if (isLastAttempt || !isTimeout) {
                throw error;
            }

            // Exponential backoff: 500ms, 1000ms
            await new Promise(r => setTimeout(r, baseDelay * attempt));
        }
    }

    throw new Error('unreachable');
}
