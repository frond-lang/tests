import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;

public class Bench {
    static void report(String name, long start, long end, long value) {
        System.out.println(name + " " + value + " " + (end - start));
    }

    static long fib(int n) {
        return n < 2 ? n : fib(n - 1) + fib(n - 2);
    }

    static void compute(int seed) {
        double[] a = new double[65536], b = new double[65536], c = new double[65536];
        for (int i = 0; i < a.length; i++) {
            a[i] = ((i * 13 + seed) % 257) / 256.0;
            b[i] = ((i * 7 + seed) % 251) / 256.0;
        }
        long start = System.nanoTime();
        for (int i = 0; i < 256; i++) {
            for (int k = 0; k < 256; k++) {
                double v = a[i * 256 + k];
                for (int j = 0; j < 256; j++) c[i * 256 + j] += v * b[k * 256 + j];
            }
        }
        long end = System.nanoTime();
        double sum = 0;
        for (double v : c) sum += v;
        report("matrix", start, end, (long)(sum * 65536));
        double roots = 0, sins = 0;
        long t0 = System.nanoTime();
        for (int i = 0; i < 524288; i++) roots += Math.sqrt(a[i & 65535] + 0.5);
        long t1 = System.nanoTime();
        for (int i = 0; i < 524288; i++) sins += Math.sin(a[i & 65535] * 3);
        long t2 = System.nanoTime();
        long f = fib(32 + seed % 2);
        long t3 = System.nanoTime();
        report("sqrt", t0, t1, (long)(roots * 1e6));
        report("sin", t1, t2, (long)(sins * 1e6));
        report("fib", t2, t3, f);
    }

    static void sorting(int seed) {
        int[] a = new int[262144], b = new int[262144];
        int x = seed;
        for (int i = 0; i < a.length; i++) {
            x ^= x << 13;
            x ^= x >>> 17;
            x ^= x << 5;
            a[i] = x >>> 1;
        }
        long start = System.nanoTime();
        for (int width = 1; width < a.length; width *= 2) {
            for (int left = 0; left < a.length; left += 2 * width) {
                int mid = left + width, end = mid + width, i = left, j = mid;
                for (int k = left; k < end; k++) {
                    if (j == end || (i < mid && a[i] <= a[j])) b[k] = a[i++];
                    else b[k] = a[j++];
                }
            }
            int[] tmp = a;
            a = b;
            b = tmp;
        }
        long finish = System.nanoTime(), sum = 0;
        for (int i = 0; i < a.length; i++) {
            if (i > 0 && a[i] < a[i - 1]) throw new AssertionError();
            sum += (long)a[i] * (i % 251 + 1);
        }
        report("sort", start, finish, sum);
    }

    record Point(long x, long y) {}

    static void containers(long seed) {
        int n = 524288;
        var xs = new ArrayList<Long>();
        long t0 = System.nanoTime();
        for (int i = 0; i < n; i++) xs.add(i ^ seed);
        long t1 = System.nanoTime(), sum = 0;
        for (int i = 0; i < n; i++) sum += xs.get((i * 4099) & 524287);
        long t2 = System.nanoTime();
        report("push", t0, t1, xs.size());
        report("list_get", t1, t2, sum);
        Point[] points = new Point[n];
        long t3 = System.nanoTime();
        for (int i = 0; i < n; i++) points[i] = new Point(i ^ seed, i + seed);
        long t4 = System.nanoTime();
        sum = 0;
        for (int i = 0; i < n; i++) {
            Point p = points[(i * 4099) & 524287];
            sum += p.x * 3 + p.y;
        }
        long t5 = System.nanoTime();
        report("record_new", t3, t4, n);
        report("record_read", t4, t5, sum);
    }

    static void integers(long seed) {
        var m = new HashMap<Long, Long>();
        long t0 = System.nanoTime();
        for (long i = 0; i < 32768; i++) m.put(i * 31 + seed, i);
        long t1 = System.nanoTime(), sum = 0;
        for (long i = 0; i < 131072; i++) sum += m.get(((i * 4099) & 32767) * 31 + seed);
        long t2 = System.nanoTime();
        report("int_set", t0, t1, m.size());
        report("int_get", t1, t2, sum);
    }

    static void maps(long seed, int repeats) {
        var m = new HashMap<String, Long>();
        String[] keys = new String[65536], missing = new String[65536];
        for (int i = 0; i < keys.length; i++) {
            keys[i] = "symbol_" + i;
            missing[i] = "absent_" + i;
            m.put(keys[i], i + seed);
        }
        long hits = 0, misses = 0, total = 0;
        long t0 = System.nanoTime();
        for (int i = 0; i < 524288; i++) if (m.containsKey(keys[(i * 4099) & 65535])) hits++;
        long t1 = System.nanoTime();
        for (int i = 0; i < 524288; i++) misses += m.getOrDefault(missing[(i * 4099) & 65535], -1L);
        long t2 = System.nanoTime();
        for (int i = 0; i < 524288 * repeats; i++) total += m.getOrDefault(keys[(i * 4099) & 65535], -1L);
        long t3 = System.nanoTime();
        report("has", t0, t1, hits);
        report("miss", t1, t2, misses);
        report("get", t2, t3, total);
    }

    static long checksum(byte[] bytes) {
        long h = 0;
        for (byte v : bytes) h = (h * 31 + (v & 255)) & 2147483647L;
        return h;
    }

    static void textBuild(int seed) {
        String[] parts = {"aB0x", "wire", "frnd", "path"};
        long t0 = System.nanoTime();
        var builder = new StringBuilder();
        for (int i = 0; i < 524288; i++) builder.append(parts[(i + seed) & 3]);
        String s = builder.toString();
        long t1 = System.nanoTime();
        String small = "";
        for (int i = 0; i < 4096; i++) small += parts[(i + seed) & 3];
        long t2 = System.nanoTime();
        report("builder", t0, t1, checksum(s.getBytes(StandardCharsets.US_ASCII)));
        report("concat", t1, t2, checksum(small.getBytes(StandardCharsets.US_ASCII)));
    }

    static boolean ident(byte c) {
        return c >= 65 && c <= 90 || c >= 97 && c <= 122 || c == 95;
    }

    static long scan(byte[] b, boolean count) {
        var m = new HashMap<String, Long>();
        long total = 0;
        for (int i = 0; i < b.length;) {
            if (!ident(b[i])) { i++; continue; }
            int start = i++;
            while (i < b.length && (ident(b[i]) || b[i] >= 48 && b[i] <= 57)) i++;
            total += i - start + 1;
            if (count) {
                var key = new String(b, start, i - start, StandardCharsets.US_ASCII);
                long n = m.getOrDefault(key, 0L) + 1;
                m.put(key, n);
                total += n;
            }
        }
        return total + m.size();
    }

    static void files(String mode) throws Exception {
        byte[] data = Files.readAllBytes(Path.of(mode.equals("source") ? "source.bin" : "input.bin"));
        if (mode.equals("source")) {
            long a = System.nanoTime();
            long words = scan(data, false);
            long b = System.nanoTime();
            long freq = scan(data, true);
            long c = System.nanoTime();
            report("scan", a, b, words);
            report("symbols", b, c, freq);
        } else {
            Path dst = Path.of("output.bin");
            long a = System.nanoTime();
            Files.write(dst, data);
            long b = System.nanoTime();
            byte[] bytes = Files.readAllBytes(dst);
            long c = System.nanoTime();
            long hash = checksum(bytes);
            long d = System.nanoTime();
            report("write", a, b, data.length);
            report("read", b, c, bytes.length);
            report("hash", c, d, hash);
        }
    }

    public static void main(String[] args) throws Exception {
        String mode = args[0];
        int seed = args[1].length();
        for (int i = 0; i < Integer.parseInt(args[3]); i++) {
            switch (mode) {
                case "compute" -> compute(seed);
                case "sort" -> sorting(seed);
                case "containers" -> containers(seed);
                case "integers" -> integers(seed);
                case "maps" -> maps(seed, args[2].length());
                case "text" -> textBuild(seed);
                case "source", "io" -> files(mode);
                case "noop" -> { }
                default -> throw new IllegalArgumentException(mode);
            }
        }
    }
}
