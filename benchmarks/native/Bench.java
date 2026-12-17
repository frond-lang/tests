import java.util.HashMap;

public class Bench {
    static int mix(int x) {
        for (int i = 0; i < 10000000; i++) {
            x ^= x << 13;
            x ^= x >>> 17;
            x ^= x << 5;
        }
        return x;
    }

    static long arraySum(int seed) {
        int[] a = new int[1048576];
        for (int i = 0; i < a.length; i++) a[i] = i ^ seed;
        long sum = 0;
        for (int i = 0; i < a.length; i++) sum += a[(i * 4099) & 1048575];
        return sum;
    }

    static HashMap<String, Long> buildTable(String[] keys) {
        var m = new HashMap<String, Long>();
        for (int i = 0; i < keys.length; i++) m.put(keys[i], (long) i);
        return m;
    }

    static long lookup(HashMap<String, Long> m, String[] keys) {
        long sum = 0;
        for (int i = 0; i < 524288; i++) sum += m.get(keys[(i * 4099) & 65535]);
        return sum;
    }

    public static void main(String[] args) {
        int seed = args[0].length();
        for (int round = 0; round <= 8; round++) {
            String[] keys = new String[65536];
            for (int i = 0; i < keys.length; i++) keys[i] = "symbol_" + i;
            long t0 = System.nanoTime();
            int x = mix(seed);
            long t1 = System.nanoTime();
            long y = arraySum(seed);
            long t2 = System.nanoTime();
            var m = buildTable(keys);
            long t3 = System.nanoTime();
            long z = lookup(m, keys);
            long t4 = System.nanoTime();
            System.out.printf("%d %d %d %d %d %d %d%n", Integer.toUnsignedLong(x), y, z,
                              t1 - t0, t2 - t1, t3 - t2, t4 - t3);
        }
    }
}
