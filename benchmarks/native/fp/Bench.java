public class Bench {
    static float chain32(float x) {
        for (int i = 0; i < 10000000; i++) x = x * (1.0f + 0x1p-23f) + 0x1p-23f;
        return x;
    }

    static double chain64(double x) {
        for (int i = 0; i < 10000000; i++) x = x * (1.0 + 0x1p-23) + 0x1p-23;
        return x;
    }

    static void update32(float[] x, float[] y) {
        for (int pass = 0; pass < 128; pass++)
            for (int i = 0; i < y.length; i++) y[i] = y[i] * 0.99609375f + x[i];
    }

    static void update64(double[] x, double[] y) {
        for (int pass = 0; pass < 128; pass++)
            for (int i = 0; i < y.length; i++) y[i] = y[i] * 0.99609375 + x[i];
    }

    static void measure(double seed) {
        float[] x32 = new float[262144], y32 = new float[262144];
        double[] x64 = new double[262144], y64 = new double[262144];
        for (int i = 0; i < x64.length; i++) {
            x64[i] = (i & 1023) * 0.0009765625;
            x32[i] = (float) x64[i];
            y32[i] = (float) seed;
            y64[i] = seed;
        }
        long t0 = System.nanoTime();
        float a = chain32((float) seed);
        long t1 = System.nanoTime();
        double b = chain64(seed);
        long t2 = System.nanoTime();
        update32(x32, y32);
        long t3 = System.nanoTime();
        update64(x64, y64);
        long t4 = System.nanoTime();
        double c = 0, d = 0;
        for (int i = 0; i < y64.length; i++) {
            c += y32[i];
            d += y64[i];
        }
        System.out.printf("%d %d %d %d %d %d %d %d%n",
                          (long)(a * 0x1p24f), (long)(b * 0x1p52),
                          (long)(c * 0x1p29), (long)(d * 0x1p29),
                          t1 - t0, t2 - t1, t3 - t2, t4 - t3);
    }

    public static void main(String[] args) {
        for (int round = 0; round <= 8; round++) measure(args[0].length() * 0.03125);
    }
}
